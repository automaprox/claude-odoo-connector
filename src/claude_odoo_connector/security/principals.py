"""Principales MCP: quién llama al servidor MCP y con qué alcance.

Un principal es un token de acceso personal (``token:<id>``) o una autorización OAuth
(``grant:<id>``). Siempre pertenece a un usuario del panel y tiene una lista de instancias
autorizadas y unos ámbitos (lectura/escritura). Se recarga de la base de datos en cada llamada,
de modo que revocar un token o cambiar sus instancias tiene efecto inmediato.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import McpToken, OAuthGrant, User
from .policy import SCOPE_READ, SCOPE_WRITE


@dataclass
class Principal:
    key: str
    kind: str  # token | grant
    label: str
    user_id: int
    user_email: str
    user_role: str
    scopes: list[str]
    all_connections: bool
    connection_ids: list[int] = field(default_factory=list)

    def can_use_connection(self, connection_id: int) -> bool:
        return self.all_connections or connection_id in self.connection_ids

    @property
    def can_write(self) -> bool:
        return SCOPE_WRITE in self.scopes


def effective_scopes(requested: list[str], user: User) -> list[str]:
    """Un usuario con rol 'viewer' nunca obtiene permiso de escritura."""
    scopes = [s for s in requested if s in (SCOPE_READ, SCOPE_WRITE)]
    if user.role == "viewer":
        scopes = [s for s in scopes if s != SCOPE_WRITE]
    if SCOPE_READ not in scopes:
        scopes.insert(0, SCOPE_READ)
    return scopes


async def load_principal(session: AsyncSession, key: str) -> Principal | None:
    kind, _, ident = key.partition(":")
    now = datetime.now(UTC)
    if kind == "token":
        tok = await session.get(McpToken, int(ident))
        if tok is None or tok.revoked_at is not None:
            return None
        if tok.expires_at is not None and _aware(tok.expires_at) < now:
            return None
        user = tok.user
        if not user.is_active:
            return None
        return Principal(
            key=key,
            kind="token",
            label=f"{user.email} · token «{tok.name}»",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
            scopes=effective_scopes(list(tok.scopes or []), user),
            all_connections=tok.all_connections,
            connection_ids=[int(x) for x in tok.connection_ids or []],
        )
    if kind == "grant":
        grant = await session.get(OAuthGrant, ident)
        if grant is None or grant.revoked_at is not None:
            return None
        user = grant.user
        if not user.is_active:
            return None
        client_name = (grant.client.client_info or {}).get("client_name") or grant.client_id
        return Principal(
            key=key,
            kind="grant",
            label=f"{user.email} · OAuth «{client_name}»",
            user_id=user.id,
            user_email=user.email,
            user_role=user.role,
            scopes=effective_scopes(list(grant.scopes or []), user),
            all_connections=grant.all_connections,
            connection_ids=[int(x) for x in grant.connection_ids or []],
        )
    return None


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
