"""Autenticación del panel, CSRF, roles y utilidades de plantillas."""

from __future__ import annotations

import secrets
import time
from collections import defaultdict, deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import FormData

from .. import __version__
from ..audit.service import Actor
from ..db.models import PendingOperation, User
from ..db.session import get_session
from ..state import get_state

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
templates.env.globals["app_version"] = __version__

ROLE_LEVEL = {"viewer": 1, "operator": 2, "admin": 3}
ROLE_LABEL = {"viewer": "Consulta", "operator": "Operador", "admin": "Administrador"}
templates.env.globals["ROLE_LABEL"] = ROLE_LABEL


def _fmt_dt(value: datetime | None, with_seconds: bool = False) -> str:
    if not value:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone().strftime("%d/%m/%Y %H:%M:%S" if with_seconds else "%d/%m/%Y %H:%M")


def _fmt_size(n: int | None) -> str:
    if not n:
        return "—"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


templates.env.filters["dt"] = _fmt_dt
templates.env.filters["size"] = _fmt_size


class LoginRequired(Exception):
    def __init__(self, next_url: str = "/"):
        self.next_url = next_url


# --------------------------------------------------------------------------- sesión
def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token


async def verify_csrf(request: Request) -> FormData:
    form = await request.form()
    sent = str(form.get("csrf_token") or request.headers.get("x-csrf-token") or "")
    expected = request.session.get("csrf")
    if not expected or not secrets.compare_digest(sent, expected):
        raise HTTPException(
            status_code=403, detail="Token CSRF no válido. Recarga la página e inténtalo de nuevo."
        )
    return form


async def current_user_optional(
    request: Request, session: AsyncSession = Depends(get_session)
) -> User | None:
    uid = request.session.get("uid")
    if not uid:
        return None
    user = await session.get(User, uid)
    if user is None or not user.is_active:
        request.session.clear()
        return None
    # Invalida sesiones abiertas antes de un cambio de contraseña.
    if request.session.get("pwd_ts") != int(user.password_changed_at.timestamp()):
        request.session.clear()
        return None
    if time.time() - request.session.get("login_ts", 0) > get_state().settings.session_max_age:
        request.session.clear()
        return None
    return user


async def current_user(request: Request, user: User | None = Depends(current_user_optional)) -> User:
    if user is None:
        raise LoginRequired(str(request.url.path) + (f"?{request.url.query}" if request.url.query else ""))
    return user


def require_role(role: str):
    async def dep(user: User = Depends(current_user)) -> User:
        if ROLE_LEVEL.get(user.role, 0) < ROLE_LEVEL[role]:
            raise HTTPException(status_code=403, detail="No tienes permisos para esta sección.")
        return user

    return dep


def login_session(request: Request, user: User) -> None:
    request.session.clear()
    request.session["uid"] = user.id
    request.session["pwd_ts"] = int(user.password_changed_at.timestamp())
    request.session["login_ts"] = int(time.time())
    request.session["csrf"] = secrets.token_urlsafe(32)


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def panel_actor(request: Request, user: User) -> Actor:
    return Actor(type="panel", label=user.email, user_id=user.id, ip=client_ip(request))


def flash(request: Request, message: str, kind: str = "ok") -> None:
    request.session.setdefault("flash", []).append({"kind": kind, "message": message})


def redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=303)


async def render(
    request: Request,
    template_name: str,
    user: User | None,
    session: AsyncSession | None = None,
    /,
    **ctx: Any,
):
    # Parámetros sólo posicionales: el contexto puede contener claves como "name" o "user" sin colisionar.
    status_code = ctx.pop("status_code", 200)
    pending = 0
    if user is not None and session is not None:
        pending = (
            await session.execute(
                select(func.count())
                .select_from(PendingOperation)
                .where(PendingOperation.status == "pending", PendingOperation.mode == "panel")
            )
        ).scalar_one()
    messages = request.session.pop("flash", [])
    return templates.TemplateResponse(
        request,
        template_name,
        {
            "user": user,
            "csrf": csrf_token(request),
            "flashes": messages,
            "pending_approvals": pending,
            "path": request.url.path,
            "role_level": ROLE_LEVEL.get(user.role, 0) if user else 0,
            "settings": get_state().settings,
            **ctx,
        },
        status_code=status_code,
    )


# --------------------------------------------------------------------------- rate limit
class RateLimiter:
    """Limitador en memoria por clave (IP): ventana deslizante."""

    def __init__(self, max_events: int, window_seconds: int):
        self.max_events = max_events
        self.window = window_seconds
        self.events: dict[str, deque[float]] = defaultdict(deque)

    def hit(self, key: str) -> bool:
        now = time.monotonic()
        q = self.events[key]
        while q and now - q[0] > self.window:
            q.popleft()
        if len(q) >= self.max_events:
            return False
        q.append(now)
        return True


login_limiter = RateLimiter(max_events=20, window_seconds=300)
