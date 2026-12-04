"""Configuración general: estado del servicio, registros técnicos y usuarios del panel."""

from __future__ import annotations

from collections import deque
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ... import __version__
from ...audit.service import record
from ...db.models import Connection, OAuthClient, User
from ...db.session import get_session, session_scope
from ...security.passwords import hash_password, password_problems
from ...state import get_state
from ..deps import ROLE_LEVEL, current_user, flash, panel_actor, redirect, render, require_role, verify_csrf

router = APIRouter()


@router.get("/healthz", include_in_schema=False)
async def healthz():
    return {"status": "ok", "version": __version__}


@router.get("/readyz", include_in_schema=False)
async def readyz():
    try:
        async with session_scope() as s:
            await s.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        return JSONResponse({"status": "error", "database": "unavailable"}, status_code=503)
    return {"status": "ok", "database": "ok", "version": __version__}


def _tail(path, lines: int = 300) -> list[str]:
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        return list(deque(fh, maxlen=lines))


@router.get("/settings")
async def settings_page(request: Request, user: User = Depends(require_role("admin")),
                        session: AsyncSession = Depends(get_session)):  # fmt: skip
    st = get_state()
    s = st.settings
    try:
        await session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:  # noqa: BLE001
        db_ok = False
    reports_size = (
        sum(p.stat().st_size for p in s.reports_dir.rglob("*") if p.is_file())
        if s.reports_dir.exists()
        else 0
    )
    info = {
        "version": __version__,
        "environment": s.environment,
        "public_url": s.public_url,
        "mcp_url": s.mcp_resource_url,
        "oauth_enabled": s.mcp_oauth_enabled,
        "static_tokens_enabled": s.mcp_static_tokens_enabled,
        "oauth_metadata": f"{s.public_url}/.well-known/oauth-authorization-server",
        "db_ok": db_ok,
        "data_dir": str(s.data_dir),
        "reports_size": reports_size,
        "connections": (await session.execute(select(func.count()).select_from(Connection))).scalar_one(),
        "oauth_clients": (await session.execute(select(func.count()).select_from(OAuthClient))).scalar_one(),
        "allow_private": s.odoo_allow_private_networks,
        "allow_http": s.odoo_allow_insecure_http,
        "report_link_ttl_h": s.report_link_ttl // 3600,
        "access_ttl_min": s.oauth_access_token_ttl // 60,
        "encryption_keys": len([k for k in s.encryption_keys.split(",") if k.strip()]),
    }
    level = request.query_params.get("level", "")
    log_lines = _tail(s.logs_dir / "app.log", 400)
    if level:
        log_lines = [line for line in log_lines if f" {level.upper()} " in line]
    return await render(
        request, "settings.html", user, session, info=info, log_lines=log_lines[-300:], level=level
    )


@router.get("/users")
async def users(request: Request, user: User = Depends(require_role("admin")),
                session: AsyncSession = Depends(get_session)):  # fmt: skip
    items = (await session.execute(select(User).order_by(User.email))).scalars().all()
    return await render(request, "users.html", user, session, items=items)


@router.post("/users")
async def user_save(request: Request, user: User = Depends(require_role("admin")),
                    session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    uid = form.get("id")
    role = str(form.get("role") or "viewer")
    if role not in ROLE_LEVEL:
        raise HTTPException(400)
    password = str(form.get("password") or "")
    if str(uid or "").isdigit():
        target = await session.get(User, int(uid))
        if target is None:
            raise HTTPException(404)
        if target.id == user.id and (role != "admin" or form.get("is_active") != "on"):
            flash(
                request, "No puedes quitarte el rol de administrador ni desactivar tu propia cuenta.", "error"
            )
            return redirect("/users")
        target.role = role
        target.name = str(form.get("name") or target.name).strip()
        target.is_active = form.get("is_active") == "on"
        action = "user_update"
    else:
        email = str(form.get("email") or "").strip().lower()
        if (
            "@" not in email
            or (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
        ):
            flash(request, "Correo no válido o ya registrado.", "error")
            return redirect("/users")
        if not password:
            flash(request, "Indica una contraseña inicial.", "error")
            return redirect("/users")
        target = User(email=email, name=str(form.get("name") or email).strip(), role=role, password_hash="")
        session.add(target)
        action = "user_create"
    if password:
        problems = password_problems(password)
        if problems:
            flash(request, " ".join(problems), "error")
            return redirect("/users")
        target.password_hash = hash_password(password)
        target.password_changed_at = datetime.now(UTC)
        target.failed_logins, target.locked_until = 0, None
    await session.flush()
    await record(panel_actor(request, user), action, "admin", "ok", session=session,
                 params={"user": target.email, "role": role, "active": target.is_active,
                         "password_changed": bool(password)})  # fmt: skip
    flash(request, f"Usuario {target.email} guardado.")
    return redirect("/users")


@router.get("/help")
async def help_page(
    request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    return await render(request, "help.html", user, session)
