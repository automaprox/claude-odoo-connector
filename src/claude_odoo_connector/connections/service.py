"""Gestión de conexiones con instancias Odoo: alta/edición, cifrado de credenciales,
comprobación de conectividad y registro (caché) de clientes Odoo por conexión."""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..db.models import Connection
from ..odoo.client import ConnectionInfo, OdooClient
from ..odoo.errors import OdooError
from ..odoo.netguard import check_url_allowed
from ..odoo.transports import OdooCredentials
from ..security.crypto import SecretBox
from ..security.policy import ConnectionPolicy


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return value[:60] or "odoo"


class ConnectionRegistry:
    """Mantiene un ``OdooClient`` por conexión y lo invalida cuando la conexión cambia."""

    def __init__(self, settings: Settings, box: SecretBox):
        self.settings = settings
        self.box = box
        self._clients: dict[int, tuple[str, OdooClient]] = {}
        self._http: dict[bool, httpx.AsyncClient] = {}

    def _http_client(self, verify: bool) -> httpx.AsyncClient:
        if verify not in self._http:
            self._http[verify] = httpx.AsyncClient(
                verify=verify,
                timeout=httpx.Timeout(self.settings.odoo_timeout, connect=10.0),
                limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
                follow_redirects=False,
            )
        return self._http[verify]

    @staticmethod
    def _fingerprint(conn: Connection) -> str:
        return f"{conn.updated_at.isoformat() if conn.updated_at else ''}|{conn.url}|{conn.database}|{conn.transport}"

    def credentials(self, conn: Connection) -> OdooCredentials:
        return OdooCredentials(
            url=conn.url,
            database=conn.database,
            username=conn.username,
            api_key=self.box.decrypt(conn.api_key_encrypted),
            verify_tls=conn.verify_tls and self.settings.odoo_verify_tls,
            timeout=self.settings.odoo_timeout,
        )

    def client_for(self, conn: Connection) -> OdooClient:
        fp = self._fingerprint(conn)
        cached = self._clients.get(conn.id)
        if cached and cached[0] == fp:
            return cached[1]
        creds = self.credentials(conn)
        client = OdooClient(
            creds,
            self._http_client(creds.verify_tls),
            transport_preference=conn.transport,
            fields_cache_ttl=self.settings.fields_cache_ttl,
        )
        self._clients[conn.id] = (fp, client)
        return client

    def forget(self, connection_id: int) -> None:
        self._clients.pop(connection_id, None)

    async def aclose(self) -> None:
        for http in self._http.values():
            await http.aclose()
        self._http.clear()
        self._clients.clear()


class ConnectionService:
    def __init__(self, session: AsyncSession, registry: ConnectionRegistry):
        self.session = session
        self.registry = registry
        self.settings = registry.settings

    async def list(self, only_enabled: bool = False) -> list[Connection]:
        stmt = select(Connection).order_by(Connection.name)
        if only_enabled:
            stmt = stmt.where(Connection.is_enabled.is_(True))
        return list((await self.session.execute(stmt)).scalars())

    async def get(self, connection_id: int) -> Connection | None:
        return await self.session.get(Connection, connection_id)

    async def get_by_slug(self, slug: str) -> Connection | None:
        return (
            await self.session.execute(select(Connection).where(Connection.slug == slug))
        ).scalar_one_or_none()

    async def _unique_slug(self, base: str, exclude_id: int | None = None) -> str:
        slug, n = base, 2
        while True:
            existing = await self.get_by_slug(slug)
            if existing is None or existing.id == exclude_id:
                return slug
            slug = f"{base}-{n}"
            n += 1

    async def validate_url(self, url: str) -> str:
        return await check_url_allowed(
            url,
            allow_private=self.settings.odoo_allow_private_networks,
            allow_http=self.settings.odoo_allow_insecure_http,
        )

    async def create(
        self,
        *,
        name: str,
        url: str,
        database: str,
        username: str,
        api_key: str,
        declared_version: str = "auto",
        transport: str = "auto",
        verify_tls: bool = True,
        notes: str = "",
        policy: ConnectionPolicy | None = None,
    ) -> Connection:
        url = await self.validate_url(url)
        if not api_key.strip():
            raise ValueError("La API key es obligatoria.")
        conn = Connection(
            slug=await self._unique_slug(slugify(name)),
            name=name.strip(),
            url=url,
            database=database.strip(),
            username=username.strip(),
            api_key_encrypted=self.registry.box.encrypt(api_key.strip()),
            api_key_hint=api_key.strip()[-4:],
            declared_version=declared_version or "auto",
            transport=transport if transport in ("auto", "json2", "jsonrpc") else "auto",
            verify_tls=verify_tls,
            notes=notes,
            policy=(policy or ConnectionPolicy()).model_dump(mode="json"),
        )
        self.session.add(conn)
        await self.session.flush()
        return conn

    async def update(self, conn: Connection, *, api_key: str | None = None, **fields: Any) -> Connection:
        if "url" in fields and fields["url"] is not None:
            fields["url"] = await self.validate_url(fields["url"])
        if "name" in fields and fields["name"] and fields["name"] != conn.name:
            conn.slug = await self._unique_slug(slugify(fields["name"]), exclude_id=conn.id)
        for key, value in fields.items():
            if value is not None and hasattr(conn, key):
                setattr(conn, key, value.strip() if isinstance(value, str) else value)
        if api_key:
            conn.api_key_encrypted = self.registry.box.encrypt(api_key.strip())
            conn.api_key_hint = api_key.strip()[-4:]
        conn.status = "unknown"
        conn.updated_at = datetime.now(UTC)
        self.registry.forget(conn.id)
        await self.session.flush()
        return conn

    async def delete(self, conn: Connection) -> None:
        self.registry.forget(conn.id)
        await self.session.delete(conn)
        await self.session.flush()

    async def test(self, conn: Connection) -> tuple[bool, str, ConnectionInfo | None]:
        """Comprueba conectividad y credenciales; actualiza el estado de la conexión."""
        info: ConnectionInfo | None = None
        try:
            await self.validate_url(conn.url)  # re-validación (DNS puede haber cambiado)
            client = self.registry.client_for(conn)
            info = await client.connect(force=True)
            client.invalidate_cache()
            modules = await client.installed_modules()
            conn.status = "ok"
            conn.detected_version = info.server_version or (info.version.label if info.version else None)
            conn.odoo_uid = info.uid
            conn.company_name = info.company_name
            conn.installed_modules = modules or None
            msg = (
                f"Conexión correcta. Odoo {conn.detected_version} vía {info.transport}; "
                f"usuario '{info.user_login}' (uid {info.uid})."
            )
            if conn.declared_version not in ("", "auto") and info.version:
                if not conn.declared_version.startswith(str(info.version.major)):
                    info.warnings.append(
                        f"La versión declarada ({conn.declared_version}) no coincide con la detectada "
                        f"({info.version.label})."
                    )
            if client.creds.api_key.startswith("ro_"):
                msg += " API key de SOLO LECTURA (Odoo 20+): Odoo rechazará cualquier escritura."
            if info.warnings:
                msg += " Avisos: " + " ".join(info.warnings)
            conn.status_message = msg
            ok = True
        except (OdooError, ValueError) as exc:
            conn.status = "error"
            conn.status_message = getattr(exc, "message", None) or str(exc)
            ok = False
        conn.last_checked_at = datetime.now(UTC)
        await self.session.flush()
        return ok, conn.status_message or "", info
