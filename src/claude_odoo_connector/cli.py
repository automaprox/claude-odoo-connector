"""Herramienta de línea de comandos `coc` para administrar el conector.

Uso habitual (dentro del contenedor):  docker compose exec app coc <orden>
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import secrets
import sys

from . import __version__


def _print(msg: str = "") -> None:
    sys.stdout.write(msg + "\n")


# ----------------------------------------------------------------------------- órdenes
def cmd_generate_keys(_args) -> int:
    from .security.crypto import generate_fernet_key

    _print("# Añade estas líneas a tu fichero .env (no las compartas ni las subas al repositorio):")
    _print(f"COC_SECRET_KEY={secrets.token_urlsafe(48)}")
    _print(f"COC_ENCRYPTION_KEYS={generate_fernet_key()}")
    _print(f"POSTGRES_PASSWORD={secrets.token_urlsafe(24)}")
    return 0


def cmd_migrate(_args) -> int:
    from .config import get_settings
    from .db.migrate import upgrade

    upgrade(get_settings().database_url)
    _print("Base de datos actualizada a la última versión del esquema.")
    return 0


async def _with_db(fn):
    from .config import get_settings
    from .db.session import dispose_engine, init_engine, session_scope

    settings = get_settings()
    init_engine(settings.database_url)
    try:
        async with session_scope() as session:
            return await fn(session, settings)
    finally:
        await dispose_engine()


def cmd_create_admin(args) -> int:
    from .bootstrap import create_admin

    password = os.environ.get("COC_NEW_ADMIN_PASSWORD") or getpass.getpass(
        "Contraseña (mín. 12 caracteres): "
    )
    if not os.environ.get("COC_NEW_ADMIN_PASSWORD") and password != getpass.getpass("Repite la contraseña: "):
        _print("Las contraseñas no coinciden.")
        return 1

    async def run(session, _settings):
        return await create_admin(session, args.email, args.name, password, source="cli")

    try:
        user = asyncio.run(_with_db(run))
    except ValueError as exc:
        _print(f"Error: {exc}")
        return 1
    _print(f"Administrador creado: {user.email}")
    return 0


def cmd_reset_password(args) -> int:
    from sqlalchemy import select

    from .db.models import User
    from .security.passwords import hash_password, password_problems

    password = os.environ.get("COC_NEW_ADMIN_PASSWORD") or getpass.getpass("Nueva contraseña: ")
    problems = password_problems(password)
    if problems:
        _print("Error: " + " ".join(problems))
        return 1

    async def run(session, _settings):
        from datetime import UTC, datetime

        user = (
            await session.execute(select(User).where(User.email == args.email.lower()))
        ).scalar_one_or_none()
        if user is None:
            return False
        user.password_hash = hash_password(password)
        user.password_changed_at = datetime.now(UTC)
        user.failed_logins, user.locked_until, user.is_active = 0, None, True
        return True

    if not asyncio.run(_with_db(run)):
        _print("No existe ese usuario.")
        return 1
    _print("Contraseña actualizada; las sesiones abiertas de ese usuario quedan invalidadas.")
    return 0


def cmd_rotate_keys(_args) -> int:
    """Vuelve a cifrar las API keys con la primera clave de COC_ENCRYPTION_KEYS."""
    from sqlalchemy import select

    from .db.models import Connection
    from .security.crypto import SecretBox

    async def run(session, settings):
        box = SecretBox(settings.encryption_keys)
        rows = (await session.execute(select(Connection))).scalars().all()
        for conn in rows:
            conn.api_key_encrypted = box.rotate(conn.api_key_encrypted)
        return len(rows)

    n = asyncio.run(_with_db(run))
    _print(f"{n} credencial(es) recifrada(s) con la clave principal. Ya puedes retirar las claves antiguas.")
    return 0


def cmd_seed(_args) -> int:
    from .reports.service import ReportEngine

    async def run(session, settings):
        return await ReportEngine(settings).seed_builtin(session)

    _print(f"Plantillas incluidas creadas: {asyncio.run(_with_db(run))}")
    return 0


def cmd_check(_args) -> int:
    """Comprueba configuración, base de datos y conectividad con cada instancia registrada."""
    from sqlalchemy import select, text

    from .config import get_settings
    from .db.models import Connection

    settings = get_settings()
    problems = settings.validate_for_runtime()
    for p in problems:
        _print(f"[CONFIG] {p}")

    async def run(session, settings):
        from .connections.service import ConnectionRegistry, ConnectionService
        from .security.crypto import SecretBox

        await session.execute(text("SELECT 1"))
        _print("[BD] Conexión correcta.")
        registry = ConnectionRegistry(settings, SecretBox(settings.encryption_keys))
        service = ConnectionService(session, registry)
        ok = True
        for conn in (await session.execute(select(Connection).order_by(Connection.name))).scalars():
            passed, message, _info = await service.test(conn)
            ok &= passed
            _print(f"[ODOO] {conn.name} ({conn.database}): {'OK' if passed else 'ERROR'} – {message}")
        await registry.aclose()
        return ok

    try:
        ok = asyncio.run(_with_db(run)) if not problems else False
    except Exception as exc:  # noqa: BLE001
        _print(f"[ERROR] {exc}")
        return 1
    return 0 if ok and not problems else 1


def cmd_serve(args) -> int:
    import uvicorn

    if not args.no_migrate:
        cmd_migrate(args)
    uvicorn.run(
        "claude_odoo_connector.main:app_factory",
        factory=True,
        host=args.host,
        port=args.port,
        proxy_headers=True,
        forwarded_allow_ips=os.environ.get("FORWARDED_ALLOW_IPS", "*"),
        log_config=None,
        server_header=False,
    )
    return 0


# ----------------------------------------------------------------------------- parser
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="coc", description="Claude–Odoo Connector: administración.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("generate-keys", help="Genera claves seguras para el fichero .env").set_defaults(
        fn=cmd_generate_keys
    )
    sub.add_parser("migrate", help="Aplica las migraciones de base de datos").set_defaults(fn=cmd_migrate)
    sp = sub.add_parser("create-admin", help="Crea un usuario administrador del panel")
    sp.add_argument("--email", required=True)
    sp.add_argument("--name", default="")
    sp.set_defaults(fn=cmd_create_admin)
    sp = sub.add_parser("reset-password", help="Restablece la contraseña de un usuario y lo desbloquea")
    sp.add_argument("--email", required=True)
    sp.set_defaults(fn=cmd_reset_password)
    sub.add_parser("rotate-keys", help="Recifra las credenciales con la clave principal").set_defaults(
        fn=cmd_rotate_keys
    )
    sub.add_parser("seed", help="Crea las plantillas de informe incluidas").set_defaults(fn=cmd_seed)
    sub.add_parser("check", help="Comprueba configuración, BD e instancias Odoo").set_defaults(fn=cmd_check)
    sp = sub.add_parser("serve", help="Aplica migraciones y arranca el servidor")
    sp.add_argument("--host", default="0.0.0.0")  # noqa: S104 - dentro del contenedor, detrás del proxy
    sp.add_argument("--port", type=int, default=8000)
    sp.add_argument("--no-migrate", action="store_true")
    sp.set_defaults(fn=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
