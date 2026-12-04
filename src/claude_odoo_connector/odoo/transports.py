"""Transportes de comunicación con Odoo.

* ``Json2Transport``: API externa JSON-2 (Odoo 19+). ``POST /json/2/<modelo>/<método>`` con
  ``Authorization: bearer <api_key>`` y ``X-Odoo-Database``. Sólo argumentos con nombre; los
  registros se indican con ``ids``. Es la API recomendada por Odoo a partir de la 19.
* ``JsonRpcTransport``: ``/jsonrpc`` con el servicio ``object.execute_kw`` (Odoo 8 → 21). Odoo lo
  marcó como obsoleto en la 19; se usa para versiones anteriores a la 19 o como alternativa.

Ambos exponen la misma interfaz ``call(model, method, ids=None, **kwargs)`` con argumentos
con nombre, de forma que el resto del sistema no depende del transporte.
"""

from __future__ import annotations

import abc
import itertools
from dataclasses import dataclass
from typing import Any

import httpx

from .errors import (
    OdooAuthenticationError,
    OdooConnectionError,
    OdooError,
    from_odoo_payload,
)

USER_AGENT = "claude-odoo-connector/1.0"


@dataclass(frozen=True)
class OdooCredentials:
    url: str
    database: str
    username: str
    api_key: str
    verify_tls: bool = True
    timeout: float = 60.0

    def __repr__(self) -> str:  # nunca exponer la API key en logs/trazas
        return f"OdooCredentials(url={self.url!r}, database={self.database!r}, username={self.username!r})"


async def fetch_version_info(http: httpx.AsyncClient, url: str) -> dict[str, Any]:
    """Versión del servidor (ruta pública ``/web/webclient/version_info``, disponible en todas las versiones)."""
    try:
        resp = await http.post(
            f"{url}/web/webclient/version_info",
            json={"jsonrpc": "2.0", "method": "call", "params": {}, "id": 1},
            headers={"User-Agent": USER_AGENT},
        )
    except httpx.HTTPError as exc:
        raise OdooConnectionError(f"No se pudo conectar con {url}: {exc.__class__.__name__}") from exc
    if resp.status_code != 200:
        raise OdooConnectionError(f"{url} respondió HTTP {resp.status_code} al consultar la versión.")
    try:
        data = resp.json()
    except ValueError as exc:
        raise OdooConnectionError(f"{url} no parece un servidor Odoo (respuesta no JSON).") from exc
    if "result" not in data:
        raise from_odoo_payload((data.get("error") or {}).get("data"))
    return data["result"]


class Transport(abc.ABC):
    name: str = "abstract"

    def __init__(self, creds: OdooCredentials, http: httpx.AsyncClient):
        self.creds = creds
        self.http = http
        self.uid: int | None = None

    @abc.abstractmethod
    async def authenticate(self) -> int: ...

    @abc.abstractmethod
    async def call(self, model: str, method: str, ids: list[int] | None = None, **kwargs: Any) -> Any: ...

    async def _post(self, path: str, **kw: Any) -> httpx.Response:
        try:
            return await self.http.post(f"{self.creds.url}{path}", timeout=self.creds.timeout, **kw)
        except httpx.TimeoutException as exc:
            raise OdooConnectionError(f"Tiempo de espera agotado al llamar a Odoo ({path}).") from exc
        except httpx.HTTPError as exc:
            raise OdooConnectionError(f"Error de red al llamar a Odoo: {exc.__class__.__name__}") from exc


class Json2Transport(Transport):
    name = "json2"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"bearer {self.creds.api_key}",
            "X-Odoo-Database": self.creds.database,
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": USER_AGENT,
        }

    async def call(self, model: str, method: str, ids: list[int] | None = None, **kwargs: Any) -> Any:
        body: dict[str, Any] = dict(kwargs)
        if ids is not None:
            body["ids"] = list(ids)
        resp = await self._post(f"/json/2/{model}/{method}", json=body, headers=self._headers())
        if resp.status_code == 200:
            return resp.json()
        try:
            payload = resp.json()
        except ValueError:
            payload = {"message": f"HTTP {resp.status_code}"}
        raise from_odoo_payload(payload, status=resp.status_code)

    async def authenticate(self) -> int:
        ctx = await self.call("res.users", "context_get")
        uid = ctx.get("uid") if isinstance(ctx, dict) else None
        if not uid:
            raise OdooAuthenticationError("La API key no identifica a ningún usuario.")
        self.uid = int(uid)
        return self.uid


class JsonRpcTransport(Transport):
    name = "jsonrpc"
    _ids = itertools.count(1)

    async def _rpc(self, service: str, method: str, args: list[Any]) -> Any:
        payload = {
            "jsonrpc": "2.0",
            "method": "call",
            "params": {"service": service, "method": method, "args": args},
            "id": next(self._ids),
        }
        resp = await self._post("/jsonrpc", json=payload, headers={"User-Agent": USER_AGENT})
        if resp.status_code == 404:
            raise OdooConnectionError("El endpoint /jsonrpc no está disponible en este servidor.", status=404)
        if resp.status_code != 200:
            raise OdooError(f"Odoo respondió HTTP {resp.status_code}", status=resp.status_code)
        data = resp.json()
        if "error" in data:
            err = data["error"] or {}
            raise from_odoo_payload(err.get("data") or {"message": err.get("message")})
        return data.get("result")

    async def authenticate(self) -> int:
        uid = await self._rpc(
            "common", "authenticate", [self.creds.database, self.creds.username, self.creds.api_key, {}]
        )
        if not uid:
            raise OdooAuthenticationError("Usuario o API key incorrectos para esta base de datos.")
        self.uid = int(uid)
        return self.uid

    async def call(self, model: str, method: str, ids: list[int] | None = None, **kwargs: Any) -> Any:
        if self.uid is None:
            await self.authenticate()
        args: list[Any] = [list(ids)] if ids is not None else []
        return await self._rpc(
            "object",
            "execute_kw",
            [self.creds.database, self.uid, self.creds.api_key, model, method, args, kwargs],
        )


TRANSPORTS: dict[str, type[Transport]] = {"json2": Json2Transport, "jsonrpc": JsonRpcTransport}


def choose_transport(preference: str, major_version: int | None) -> str:
    """JSON-2 para Odoo >= 19 (API recomendada); JSON-RPC para versiones anteriores."""
    if preference in TRANSPORTS:
        return preference
    if major_version is not None and major_version >= 19:
        return "json2"
    return "jsonrpc"
