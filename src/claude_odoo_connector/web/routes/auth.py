"""Inicio de sesión, configuración inicial y cuenta personal."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...audit.service import Actor, record
from ...db.models import User
from ...db.session import get_session
from ...security.crypto import constant_time_equals
from ...security.passwords import hash_password, needs_rehash, password_problems, verify_password
from ...state import get_state
from ..deps import (
    client_ip,
    current_user,
    current_user_optional,
    flash,
    login_limiter,
    login_session,
    panel_actor,
    redirect,
    render,
    verify_csrf,
)

router = APIRouter()


def _safe_next(url: str | None) -> str:
    if not url or not url.startswith("/") or url.startswith("//") or "\\" in url:
        return "/"
    return url


async def _user_count(session: AsyncSession) -> int:
    return (await session.execute(select(func.count()).select_from(User))).scalar_one()


@router.get("/login")
async def login_form(request: Request, next: str = "/", session: AsyncSession = Depends(get_session),
                     user: User | None = Depends(current_user_optional)):  # fmt: skip
    if await _user_count(session) == 0:
        return redirect("/setup")
    if user is not None:
        return redirect(_safe_next(next))
    return await render(request, "login.html", None, next=_safe_next(next))


@router.post("/login")
async def login(request: Request, session: AsyncSession = Depends(get_session)):
    form = await verify_csrf(request)
    email = str(form.get("email") or "").strip().lower()
    password = str(form.get("password") or "")
    next_url = _safe_next(str(form.get("next") or "/"))
    ip = client_ip(request) or "?"
    settings = get_state().settings
    generic_error = "Correo o contraseña incorrectos."

    if not login_limiter.hit(ip):
        await record(
            Actor("panel", email or "?", ip=ip), "login", "auth", "denied", message="Demasiados intentos"
        )
        return await render(request, "login.html", None, next=next_url, error="Demasiados intentos. Espera unos minutos.",
                            status_code=429)  # fmt: skip

    user = (await session.execute(select(User).where(User.email == email))).scalar_one_or_none()
    now = datetime.now(UTC)
    if user is not None and user.locked_until and user.locked_until.replace(tzinfo=UTC) > now:
        await record(
            Actor("panel", email, user_id=user.id, ip=ip),
            "login",
            "auth",
            "denied",
            message="Cuenta bloqueada",
        )
        return await render(request, "login.html", None, next=next_url,
                            error="Cuenta bloqueada temporalmente por intentos fallidos.", status_code=403)  # fmt: skip
    if user is None or not user.is_active or not verify_password(user.password_hash, password):
        if user is not None:
            user.failed_logins += 1
            if user.failed_logins >= settings.login_max_attempts:
                user.locked_until = now + timedelta(seconds=settings.login_lockout_seconds)
                user.failed_logins = 0
        await record(Actor("panel", email or "?", ip=ip), "login", "auth", "error", message="Credenciales incorrectas",
                     session=session)  # fmt: skip
        return await render(request, "login.html", None, next=next_url, error=generic_error, status_code=401)

    user.failed_logins = 0
    user.locked_until = None
    user.last_login_at = now
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    login_session(request, user)
    await record(panel_actor(request, user), "login", "auth", "ok", session=session)
    return redirect(next_url)


@router.post("/logout")
async def logout(
    request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    await verify_csrf(request)
    await record(panel_actor(request, user), "logout", "auth", "ok", session=session)
    request.session.clear()
    return redirect("/login")


@router.get("/setup")
async def setup_form(request: Request, session: AsyncSession = Depends(get_session)):
    if await _user_count(session) > 0:
        return redirect("/login")
    return await render(request, "setup.html", None)


@router.post("/setup")
async def setup(request: Request, session: AsyncSession = Depends(get_session)):
    form = await verify_csrf(request)
    if await _user_count(session) > 0:
        return redirect("/login")
    email = str(form.get("email") or "").strip().lower()
    name = str(form.get("name") or "").strip()
    password = str(form.get("password") or "")
    errors = password_problems(password)
    code = get_state().setup_code
    if not code or not constant_time_equals(str(form.get("setup_code") or "").strip(), code):
        errors.insert(
            0,
            "Código de configuración incorrecto. Consúltalo en el registro del servidor "
            "(docker compose logs app).",
        )
    if password != form.get("password2"):
        errors.append("Las contraseñas no coinciden.")
    if "@" not in email or not name:
        errors.append("Indica un nombre y un correo válidos.")
    if errors:
        return await render(
            request, "setup.html", None, errors=errors, email=email, name=name, status_code=400
        )
    user = User(email=email, name=name, password_hash=hash_password(password), role="admin")
    session.add(user)
    await session.flush()
    await record(Actor("panel", email, user_id=user.id, ip=client_ip(request)), "setup_admin", "admin", "ok",
                 session=session)  # fmt: skip
    get_state().setup_code = None
    login_session(request, user)
    flash(request, "Administrador creado. Registra ahora tu primera instancia de Odoo.")
    return redirect("/connections/new")


@router.get("/account")
async def account(
    request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    return await render(request, "account.html", user, session)


@router.post("/account/password")
async def change_password(request: Request, user: User = Depends(current_user),
                          session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    current = str(form.get("current") or "")
    new = str(form.get("new") or "")
    errors = [] if verify_password(user.password_hash, current) else ["La contraseña actual no es correcta."]
    errors += password_problems(new)
    if new != form.get("new2"):
        errors.append("Las contraseñas nuevas no coinciden.")
    if errors:
        return await render(request, "account.html", user, session, errors=errors, status_code=400)
    user.password_hash = hash_password(new)
    user.password_changed_at = datetime.now(UTC)
    await session.flush()
    await record(panel_actor(request, user), "change_password", "auth", "ok", session=session)
    login_session(request, user)
    flash(request, "Contraseña actualizada. Las demás sesiones abiertas se han cerrado.")
    return redirect("/account")
