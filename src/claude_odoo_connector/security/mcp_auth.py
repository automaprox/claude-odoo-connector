"""Autenticación del endpoint MCP.

Se admiten dos mecanismos (ambos configurables):

* **Tokens de acceso personales** (``coc_pat_…``), creados en el panel y enviados por el cliente en
  la cabecera ``Authorization: Bearer``. Útiles para Claude Code, la API de Anthropic (MCP
  connector) o conectores personalizados de claude.ai con cabeceras.
* **OAuth 2.1** (registro dinámico de clientes + PKCE S256), el flujo estándar de los conectores
  personalizados de claude.ai / Claude Desktop. El usuario inicia sesión en el panel, elige las
  instancias y el nivel de acceso, y se emite un token ligado a esa autorización.

Todos los tokens se guardan únicamente como hash SHA-256.
"""

from __future__ import annotations

import secrets
import time
from datetime import UTC, datetime, timedelta
from typing import Any

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from sqlalchemy import select, update

from ..config import Settings
from ..db.models import McpToken, OAuthClient, OAuthCode, OAuthGrant, OAuthPendingAuthorization
from ..db.models import OAuthToken as OAuthTokenRow
from ..db.session import session_scope
from .crypto import generate_token, hash_token

PAT_PREFIX = "coc_pat"
ACCESS_PREFIX = "coc_at"
REFRESH_PREFIX = "coc_rt"
CODE_TTL = 300
PENDING_TTL = 900


def _ts(dt: datetime | None) -> int | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp())


def _now() -> datetime:
    return datetime.now(UTC)


class ConnectorTokenVerifier:
    """Verifica tokens personales y tokens OAuth emitidos por este servidor."""

    def __init__(self, settings: Settings):
        self.settings = settings

    async def verify_token(self, token: str) -> AccessToken | None:
        if not token or len(token) > 300:
            return None
        if token.startswith(PAT_PREFIX + "_"):
            if not self.settings.mcp_static_tokens_enabled:
                return None
            return await self._verify_pat(token)
        if token.startswith(ACCESS_PREFIX + "_") and self.settings.mcp_oauth_enabled:
            return await self._verify_oauth(token)
        return None

    async def _verify_pat(self, token: str) -> AccessToken | None:
        async with session_scope() as s:
            row = (
                await s.execute(select(McpToken).where(McpToken.token_hash == hash_token(token)))
            ).scalar_one_or_none()
            if row is None or row.revoked_at is not None or not row.user.is_active:
                return None
            if row.expires_at is not None and _ts(row.expires_at) < time.time():
                return None
            row.last_used_at = _now()
            return AccessToken(
                token=token,
                client_id=f"pat:{row.id}",
                scopes=list(row.scopes or []),
                expires_at=_ts(row.expires_at),
                subject=f"token:{row.id}",
                claims={"principal": f"token:{row.id}"},
            )

    async def _verify_oauth(self, token: str) -> AccessToken | None:
        async with session_scope() as s:
            row = await s.get(OAuthTokenRow, hash_token(token))
            if row is None or row.kind != "access" or row.revoked_at is not None:
                return None
            if row.expires_at is not None and _ts(row.expires_at) < time.time():
                return None
            grant = row.grant
            if grant.revoked_at is not None or not grant.user.is_active:
                return None
            if row.resource and row.resource.rstrip("/") != self.settings.mcp_resource_url.rstrip("/"):
                return None  # token emitido para otro recurso (RFC 8707)
            grant.last_used_at = _now()
            return AccessToken(
                token=token,
                client_id=row.client_id,
                scopes=list(row.scopes or []),
                expires_at=_ts(row.expires_at),
                resource=row.resource,
                subject=f"grant:{grant.id}",
                claims={"principal": f"grant:{grant.id}"},
            )


class ConnectorOAuthProvider:
    """Servidor de autorización OAuth 2.1 respaldado por PostgreSQL."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self._verifier = ConnectorTokenVerifier(settings)

    # --- clientes -------------------------------------------------------------
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        async with session_scope() as s:
            row = await s.get(OAuthClient, client_id)
            return OAuthClientInformationFull.model_validate(row.client_info) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        async with session_scope() as s:
            s.add(
                OAuthClient(client_id=client_info.client_id, client_info=client_info.model_dump(mode="json"))
            )

    # --- autorización ---------------------------------------------------------
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        req_id = secrets.token_urlsafe(24)
        async with session_scope() as s:
            s.add(
                OAuthPendingAuthorization(
                    id=req_id,
                    client_id=client.client_id,
                    params=params.model_dump(mode="json"),
                    expires_at=_now() + timedelta(seconds=PENDING_TTL),
                )
            )
        return f"{self.settings.public_url}/oauth/consent?request={req_id}"

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str):
        async with session_scope() as s:
            row = await s.get(OAuthCode, hash_token(authorization_code))
            if row is None or row.client_id != client.client_id:
                return None
            d = row.data
            return AuthorizationCode(
                code=authorization_code,
                scopes=d["scopes"],
                expires_at=_ts(row.expires_at),
                client_id=row.client_id,
                code_challenge=d["code_challenge"],
                redirect_uri=d["redirect_uri"],
                redirect_uri_provided_explicitly=d["redirect_uri_provided_explicitly"],
                resource=d.get("resource"),
                subject=row.grant_id,
            )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        async with session_scope() as s:
            row = await s.get(OAuthCode, hash_token(authorization_code.code))
            if row is None:
                raise TokenError("invalid_grant", "Código de autorización ya utilizado o inexistente")
            grant_id = row.grant_id
            await s.delete(row)  # uso único
            return await self._issue(
                s, grant_id, client.client_id, authorization_code.scopes, authorization_code.resource
            )

    async def _issue(
        self, s, grant_id: str, client_id: str, scopes: list[str], resource: str | None
    ) -> OAuthToken:
        access = generate_token(ACCESS_PREFIX)
        refresh = generate_token(REFRESH_PREFIX)
        now = _now()
        s.add(
            OAuthTokenRow(
                token_hash=hash_token(access),
                kind="access",
                grant_id=grant_id,
                client_id=client_id,
                scopes=scopes,
                resource=resource,
                expires_at=now + timedelta(seconds=self.settings.oauth_access_token_ttl),
            )
        )
        s.add(
            OAuthTokenRow(
                token_hash=hash_token(refresh),
                kind="refresh",
                grant_id=grant_id,
                client_id=client_id,
                scopes=scopes,
                resource=resource,
                expires_at=now + timedelta(seconds=self.settings.oauth_refresh_token_ttl),
            )
        )
        return OAuthToken(
            access_token=access,
            expires_in=self.settings.oauth_access_token_ttl,
            scope=" ".join(scopes),
            refresh_token=refresh,
        )

    # --- refresco -------------------------------------------------------------
    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str):
        async with session_scope() as s:
            row = await s.get(OAuthTokenRow, hash_token(refresh_token))
            if (
                row is None
                or row.kind != "refresh"
                or row.client_id != client.client_id
                or row.revoked_at is not None
                or row.grant.revoked_at is not None
            ):
                return None
            if row.expires_at is not None and _ts(row.expires_at) < time.time():
                return None
            return RefreshToken(
                token=refresh_token,
                client_id=row.client_id,
                scopes=list(row.scopes or []),
                expires_at=_ts(row.expires_at),
                resource=row.resource,
                subject=row.grant_id,
            )

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        async with session_scope() as s:
            row = await s.get(OAuthTokenRow, hash_token(refresh_token.token))
            if row is None or row.revoked_at is not None:
                raise TokenError("invalid_grant", "Refresh token no válido")
            row.revoked_at = _now()  # rotación de refresh tokens (clientes públicos)
            granted = [sc for sc in (scopes or refresh_token.scopes) if sc in refresh_token.scopes]
            return await self._issue(s, row.grant_id, client.client_id, granted, refresh_token.resource)

    # --- tokens de acceso -----------------------------------------------------
    async def load_access_token(self, token: str) -> AccessToken | None:
        return await self._verifier.verify_token(token)

    async def revoke_token(self, token: Any) -> None:
        value = getattr(token, "token", token)
        async with session_scope() as s:
            row = await s.get(OAuthTokenRow, hash_token(value))
            if row is not None:
                await s.execute(
                    update(OAuthTokenRow)
                    .where(OAuthTokenRow.grant_id == row.grant_id)
                    .values(revoked_at=_now())
                )

    async def exchange_identity_assertion(self, *args: Any, **kwargs: Any):  # pragma: no cover
        raise TokenError("unsupported_grant_type", "No soportado")


async def create_grant_and_code(
    *,
    pending: OAuthPendingAuthorization,
    user_id: int,
    scopes: list[str],
    all_connections: bool,
    connection_ids: list[int],
    session,
) -> str:
    """Tras el consentimiento del usuario: crea la autorización y el código de un solo uso."""
    params = pending.params
    grant = OAuthGrant(
        client_id=pending.client_id,
        user_id=user_id,
        scopes=scopes,
        all_connections=all_connections,
        connection_ids=connection_ids,
        resource=params.get("resource"),
    )
    session.add(grant)
    await session.flush()
    code = secrets.token_urlsafe(32)
    session.add(
        OAuthCode(
            code_hash=hash_token(code),
            grant_id=grant.id,
            client_id=pending.client_id,
            data={
                "scopes": scopes,
                "code_challenge": params["code_challenge"],
                "redirect_uri": params["redirect_uri"],
                "redirect_uri_provided_explicitly": params["redirect_uri_provided_explicitly"],
                "resource": params.get("resource"),
            },
            expires_at=_now() + timedelta(seconds=CODE_TTL),
        )
    )
    await session.delete(pending)
    return code
