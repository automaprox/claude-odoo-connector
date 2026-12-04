"""Tareas de arranque: administrador inicial y código de configuración de un solo uso."""

from __future__ import annotations

import logging
import secrets

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from .audit.service import Actor, record
from .config import Settings
from .db.models import User
from .security.passwords import hash_password, password_problems

logger = logging.getLogger("coc.bootstrap")


async def user_count(session: AsyncSession) -> int:
    return (await session.execute(select(func.count()).select_from(User))).scalar_one()


async def create_admin(session: AsyncSession, email: str, name: str, password: str, *, source: str) -> User:
    problems = password_problems(password)
    if problems:
        raise ValueError(" ".join(problems))
    email = email.strip().lower()
    if "@" not in email:
        raise ValueError("Correo no válido.")
    if (await session.execute(select(User).where(User.email == email))).scalar_one_or_none():
        raise ValueError(f"Ya existe un usuario con el correo {email}.")
    user = User(
        email=email, name=name or email.split("@")[0], password_hash=hash_password(password), role="admin"
    )
    session.add(user)
    await session.flush()
    await record(Actor("system", source, user_id=user.id), "create_admin", "admin", "ok", session=session)
    return user


async def bootstrap(session: AsyncSession, settings: Settings) -> str | None:
    """Crea el administrador desde variables de entorno o devuelve un código para /setup.

    Devuelve el código de configuración (o None si ya hay usuarios)."""
    if await user_count(session) > 0:
        return None
    if settings.bootstrap_admin_email and settings.bootstrap_admin_password:
        try:
            await create_admin(session, settings.bootstrap_admin_email, "Administrador",
                               settings.bootstrap_admin_password, source="bootstrap-env")  # fmt: skip
            logger.warning("Administrador inicial creado desde COC_BOOTSTRAP_ADMIN_EMAIL. "
                           "Elimina COC_BOOTSTRAP_ADMIN_PASSWORD del fichero .env.")  # fmt: skip
            return None
        except ValueError as exc:
            logger.error("No se pudo crear el administrador inicial desde el entorno: %s", exc)
    code = "-".join(secrets.token_hex(3).upper() for _ in range(3))
    logger.warning("No hay usuarios. Abre %s/setup e introduce el código de configuración: %s",
                   settings.public_url, code)  # fmt: skip
    return code
