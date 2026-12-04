"""Contexto de cada llamada MCP: principal autenticado, instancia activa y utilidades comunes."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..audit.service import Actor, record
from ..db.models import ActiveInstance, Connection
from ..db.session import session_scope
from ..odoo.client import OdooClient
from ..odoo.domain import DomainError
from ..odoo.errors import OdooError
from ..security.policy import ConnectionPolicy, PolicyDenied
from ..security.principals import Principal, load_principal
from ..state import AppState, get_state


def dumps(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def instance_ref(conn: Connection) -> dict[str, Any]:
    return {"instance": conn.slug, "name": conn.name, "database": conn.database}


@dataclass
class ToolContext:
    state: AppState
    session: AsyncSession
    principal: Principal
    actor: Actor
    session_key: str
    started: float = field(default_factory=time.monotonic)
    current: Connection | None = None  # instancia sobre la que actúa la llamada (para auditoría)

    # ------------------------------------------------------------- instancias
    async def allowed_connections(self) -> list[Connection]:
        stmt = select(Connection).where(Connection.is_enabled.is_(True)).order_by(Connection.name)
        conns = list((await self.session.execute(stmt)).scalars())
        return [c for c in conns if self.principal.can_use_connection(c.id)]

    async def _active_row(self) -> ActiveInstance | None:
        for skey in ([self.session_key] if self.session_key else []) + [""]:
            row = await self.session.get(ActiveInstance, (self.principal.key, skey))
            if row is not None:
                return row
        return None

    async def active_connection(self, *, auto_select: bool = True) -> Connection | None:
        row = await self._active_row()
        if row is not None:
            conn = await self.session.get(Connection, row.connection_id)
            if conn is not None and conn.is_enabled and self.principal.can_use_connection(conn.id):
                if self.session_key and row.session_key != self.session_key:
                    await self.set_active(conn)  # fija la selección para esta sesión MCP
                return conn
        if auto_select:
            allowed = await self.allowed_connections()
            if len(allowed) == 1:
                await self.set_active(allowed[0])
                return allowed[0]
        return None

    async def set_active(self, conn: Connection) -> None:
        for skey in {self.session_key, ""}:
            row = await self.session.get(ActiveInstance, (self.principal.key, skey))
            if row is None:
                self.session.add(
                    ActiveInstance(principal_key=self.principal.key, session_key=skey, connection_id=conn.id)
                )
            else:
                row.connection_id = conn.id
        await self.session.flush()

    async def require_connection(self, instance: str | None = None, *, strict: bool = False) -> Connection:
        """Devuelve la instancia activa. Si se indica ``instance`` debe coincidir con la activa:
        es la salvaguarda contra operar por error sobre otra base de datos."""
        conn = await self.active_connection()
        if conn is None:
            names = ", ".join(f"{c.slug} ({c.name})" for c in await self.allowed_connections()) or "ninguna"
            raise ToolError(
                "No hay ninguna instancia de Odoo seleccionada. Pregunta al usuario sobre cuál quiere trabajar "
                f"y usa select_instance. Instancias disponibles: {names}."
            )
        if strict and not instance:
            raise ToolError(
                f"Esta operación modifica datos: indica explícitamente instance='{conn.slug}' "
                f"(instancia activa: {conn.name}, base de datos {conn.database})."
            )
        if instance and instance.strip().lower() not in (conn.slug, conn.name.lower()):
            raise ToolError(
                f"Protección de instancia: la instancia activa es '{conn.slug}' ({conn.name}, BD {conn.database}) "
                f"pero la petición indica '{instance}'. No se ha ejecutado nada. Si el usuario quiere trabajar "
                "sobre otra instancia, cámbiala antes con select_instance."
            )
        return conn

    def client(self, conn: Connection) -> OdooClient:
        return self.state.registry.client_for(conn)

    @staticmethod
    def policy(conn: Connection) -> ConnectionPolicy:
        return ConnectionPolicy.from_db(conn.policy)

    # ------------------------------------------------------------- auditoría
    async def audit(self, action: str, category: str, status: str, **kw: Any) -> None:
        kw.setdefault("duration_ms", int((time.monotonic() - self.started) * 1000))
        await record(self.actor, action, category, status, session=self.session, **kw)


def _client_ip(ctx: Context | None) -> str | None:
    headers = ctx.headers if ctx is not None else None
    if not headers:
        return None
    for name in ("x-real-ip", "x-forwarded-for"):
        value = headers.get(name)
        if value:
            return value.split(",")[0].strip()[:64]
    return None


@asynccontextmanager
async def tool_context(ctx: Context | None) -> AsyncIterator[ToolContext]:
    token = get_access_token()
    if token is None:
        raise ToolError("No autenticado.")
    principal_key = (token.claims or {}).get("principal") or token.subject
    state = get_state()
    async with session_scope() as session:
        principal = await load_principal(session, principal_key or "")
        if principal is None:
            raise ToolError("Credencial revocada, caducada o sin usuario activo.")
        headers = (ctx.headers if ctx is not None else None) or {}
        session_key = (headers.get("mcp-session-id") or "")[:128]
        actor = Actor(
            type="mcp",
            label=principal.label,
            user_id=principal.user_id,
            principal_key=principal.key,
            ip=_client_ip(ctx),
            mcp_session=session_key or None,
        )
        yield ToolContext(
            state=state, session=session, principal=principal, actor=actor, session_key=session_key
        )


def translate_error(exc: Exception) -> ToolError:
    """Convierte excepciones conocidas en errores legibles para Claude (sin trazas)."""
    if isinstance(exc, ToolError):
        return exc
    if isinstance(exc, PolicyDenied):
        return ToolError(f"Operación no permitida: {exc.message}")
    if isinstance(exc, DomainError):
        return ToolError(f"Consulta no válida: {exc}")
    if isinstance(exc, OdooError):
        return ToolError(f"Odoo devolvió un error ({exc.kind}): {exc.message}")
    if isinstance(exc, ValueError):
        return ToolError(f"Parámetros no válidos: {exc}")
    return ToolError("Error interno del conector. El incidente ha quedado registrado.")
