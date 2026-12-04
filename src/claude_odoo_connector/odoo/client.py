"""Cliente de alto nivel para una instancia/base de datos concreta de Odoo.

Un ``OdooClient`` está ligado a UNA url + base de datos + usuario + API key: no hay forma de
dirigir una llamada a otra base de datos a través de él (aislamiento por construcción).
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any

import httpx

from .domain import validate_domain, validate_fields
from .errors import OdooConnectionError, OdooError, OdooNotFoundError
from .transports import (
    TRANSPORTS,
    JsonRpcTransport,
    OdooCredentials,
    Transport,
    choose_transport,
    fetch_version_info,
)
from .versions import OdooVersion, parse_version

FIELD_ATTRIBUTES = ["string", "type", "required", "readonly", "relation", "selection", "help", "store"]
EXCLUDED_DEFAULT_TYPES = {
    "binary",
    "html",
    "one2many",
    "many2many",
    "properties",
    "properties_definition",
    "json",
}
PRIORITY_FIELDS = [
    "display_name", "name", "ref", "partner_id", "email", "phone", "mobile", "city", "state_id",
    "country_id", "user_id", "team_id", "stage_id", "state", "type", "priority", "probability",
    "expected_revenue", "amount_untaxed", "amount_total", "amount_residual", "currency_id",
    "payment_state", "move_type", "invoice_date", "invoice_date_due", "date_order", "date_deadline",
    "date", "list_price", "default_code", "categ_id", "project_id", "company_id", "active",
    "create_date", "write_date",
]  # fmt: skip
MAX_DEFAULT_FIELDS = 18


@dataclass
class ConnectionInfo:
    version: OdooVersion | None
    server_version: str
    transport: str
    uid: int
    user_name: str
    user_login: str
    company_name: str | None
    warnings: list[str] = field(default_factory=list)


class OdooClient:
    def __init__(
        self,
        creds: OdooCredentials,
        http: httpx.AsyncClient,
        *,
        transport_preference: str = "auto",
        fields_cache_ttl: int = 600,
    ):
        self.creds = creds
        self.http = http
        self.transport_preference = transport_preference
        self.fields_cache_ttl = fields_cache_ttl
        self.version: OdooVersion | None = None
        self.transport: Transport | None = None
        self.info: ConnectionInfo | None = None
        self._fields_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------------ conexión
    async def connect(self, force: bool = False) -> ConnectionInfo:
        async with self._lock:
            if self.info is not None and not force:
                return self.info
            version_info = await fetch_version_info(self.http, self.creds.url)
            self.version = parse_version(version_info)
            name = choose_transport(self.transport_preference, self.version.major if self.version else None)
            transport = TRANSPORTS[name](self.creds, self.http)
            try:
                uid = await transport.authenticate()
            except (OdooNotFoundError, OdooConnectionError) as exc:
                # JSON-2 puede estar deshabilitado/no disponible: alternativa JSON-RPC si es automático.
                if self.transport_preference != "auto" or name != "json2" or exc.status not in (404, None):
                    raise
                transport = TRANSPORTS["jsonrpc"](self.creds, self.http)
                uid = await transport.authenticate()
                name = "jsonrpc"
            self.transport = transport
            users = await transport.call("res.users", "read", [uid], fields=["name", "login", "company_id"])
            user = users[0] if users else {}
            warnings = []
            login = str(user.get("login") or "")
            if login and self.creds.username and login.lower() != self.creds.username.lower():
                warnings.append(
                    f"La API key pertenece al usuario '{login}', no a '{self.creds.username}' como está configurado."
                )
            company = user.get("company_id")
            self.info = ConnectionInfo(
                version=self.version,
                server_version=str(version_info.get("server_version", "")),
                transport=name,
                uid=uid,
                user_name=str(user.get("name") or ""),
                user_login=login,
                company_name=company[1] if isinstance(company, list) and len(company) > 1 else None,
                warnings=warnings,
            )
            return self.info

    async def _t(self) -> Transport:
        if self.transport is None:
            await self.connect()
        assert self.transport is not None
        return self.transport

    async def call(self, model: str, method: str, ids: list[int] | None = None, **kwargs: Any) -> Any:
        transport = await self._t()
        return await transport.call(model, method, ids, **kwargs)

    # ------------------------------------------------------------------ metadatos
    async def fields(self, model: str) -> dict[str, Any]:
        now = time.monotonic()
        cached = self._fields_cache.get(model)
        if cached and now - cached[0] < self.fields_cache_ttl:
            return cached[1]
        result = await self.call(model, "fields_get", attributes=FIELD_ATTRIBUTES)
        self._fields_cache[model] = (now, result)
        return result

    def invalidate_cache(self) -> None:
        self._fields_cache.clear()

    async def model_exists(self, model: str) -> bool:
        try:
            await self.fields(model)
            return True
        except OdooNotFoundError:
            return False
        except OdooError as exc:
            if "does not exist" in exc.message:
                return False
            raise

    async def list_models(self, search: str | None = None, limit: int = 80) -> list[dict[str, Any]]:
        domain: list = [["transient", "=", False]]
        if search:
            domain = [
                "&",
                ["transient", "=", False],
                "|",
                ["model", "ilike", search],
                ["name", "ilike", search],
            ]
        return await self.call(
            "ir.model", "search_read", domain=domain, fields=["model", "name"], limit=limit, order="model"
        )

    async def installed_modules(self) -> list[str]:
        try:
            rows = await self.call(
                "ir.module.module", "search_read", domain=[["state", "=", "installed"]], fields=["name"]
            )
            return sorted(r["name"] for r in rows)
        except OdooError:
            return []

    async def default_fields(self, model: str) -> list[str]:
        fields = await self.fields(model)
        chosen = [
            f for f in PRIORITY_FIELDS if f in fields and fields[f].get("type") not in EXCLUDED_DEFAULT_TYPES
        ]
        if len(chosen) < MAX_DEFAULT_FIELDS:
            for name, meta in fields.items():
                if len(chosen) >= MAX_DEFAULT_FIELDS:
                    break
                if name in chosen or name.startswith(("message_", "activity_", "website_", "access_", "__")):
                    continue
                if meta.get("type") in EXCLUDED_DEFAULT_TYPES or not meta.get("store", True):
                    continue
                if meta.get("required"):
                    chosen.append(name)
        return chosen[:MAX_DEFAULT_FIELDS]

    # ------------------------------------------------------------------ lectura
    async def search_read(
        self,
        model: str,
        domain: Any = None,
        fields: list[str] | None = None,
        limit: int = 80,
        offset: int = 0,
        order: str | None = None,
        context: dict | None = None,
    ) -> list[dict[str, Any]]:
        meta = await self.fields(model)
        domain = validate_domain(domain, meta, model)
        fields = validate_fields(fields, meta, model) or await self.default_fields(model)
        kwargs: dict[str, Any] = {"domain": domain, "fields": fields, "limit": limit, "offset": offset}
        if order:
            kwargs["order"] = _validate_order(order, meta)
        if context:
            kwargs["context"] = context
        return await self.call(model, "search_read", **kwargs)

    async def read(self, model: str, ids: list[int], fields: list[str] | None = None) -> list[dict[str, Any]]:
        meta = await self.fields(model)
        fields = validate_fields(fields, meta, model) or await self.default_fields(model)
        return await self.call(model, "read", list(ids), fields=fields)

    async def count(self, model: str, domain: Any = None) -> int:
        meta = await self.fields(model)
        return await self.call(model, "search_count", domain=validate_domain(domain, meta, model))

    async def aggregate(
        self,
        model: str,
        domain: Any,
        groupby: list[str],
        measures: list[str],
        order: str | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """Agrupa y agrega (sum, avg, min, max, count_distinct...). Resultado normalizado:

        ``[{"group": {"stage_id": [1, "New"]}, "count": 3, "measures": {"expected_revenue:sum": 104000.0}}]``
        """
        meta = await self.fields(model)
        domain = validate_domain(domain, meta, model)
        validate_fields([g.split(":", 1)[0] for g in groupby], meta, model)
        validate_fields([m.split(":", 1)[0] for m in measures], meta, model)
        for m in measures:
            if ":" not in m:
                raise ValueError(f"La medida '{m}' debe indicar la agregación, p. ej. '{m}:sum'.")
        if self.version is None:
            await self.connect()
        rows: list[dict[str, Any]] = []
        if self.version and self.version.uses_formatted_read_group:
            kwargs: dict[str, Any] = {
                "domain": domain,
                "groupby": groupby,
                "aggregates": [*measures, "__count"],
            }
            if order:
                kwargs["order"] = order
            if limit:
                kwargs["limit"] = limit
            raw = await self.call(model, "formatted_read_group", **kwargs)
            for r in raw:
                rows.append(
                    {
                        "group": {g: _group_value(g, r.get(g)) for g in groupby},
                        "count": r.get("__count"),
                        "measures": {m: r.get(m) for m in measures},
                    }
                )
        else:
            kwargs = {"domain": domain, "fields": measures, "groupby": groupby, "lazy": False}
            if order:
                kwargs["orderby"] = order
            if limit:
                kwargs["limit"] = limit
            raw = await self.call(model, "read_group", **kwargs)
            for r in raw:
                rows.append(
                    {
                        "group": {g: _group_value(g, r.get(g)) for g in groupby},
                        "count": r.get("__count"),
                        "measures": {m: r.get(m.split(":", 1)[0]) for m in measures},
                    }
                )
        return rows

    # ------------------------------------------------------------------ escritura
    async def create(self, model: str, values: list[dict[str, Any]]) -> list[int]:
        meta = await self.fields(model)
        for vals in values:
            validate_fields(list(vals.keys()), meta, model)
        transport = await self._t()
        if isinstance(transport, JsonRpcTransport):
            # En JSON-RPC (execute_kw), create es @api.model_create_multi y exige vals_list como primer
            # argumento POSICIONAL (con nombre falla en Odoo 17/18). Ocupa el hueco de "ids" del transporte.
            result = await transport.call(model, "create", values)
        else:
            # JSON-2 sólo admite argumentos con nombre.
            result = await transport.call(model, "create", vals_list=values)
        return result if isinstance(result, list) else [result]

    async def write(self, model: str, ids: list[int], values: dict[str, Any]) -> bool:
        meta = await self.fields(model)
        validate_fields(list(values.keys()), meta, model)
        return await self.call(model, "write", list(ids), vals=values)

    async def unlink(self, model: str, ids: list[int]) -> bool:
        return await self.call(model, "unlink", list(ids))

    async def message_post(self, model: str, res_id: int, body: str, *, internal_note: bool = True) -> Any:
        return await self.call(
            model,
            "message_post",
            [res_id],
            body=body,
            message_type="comment",
            subtype_xmlid="mail.mt_note" if internal_note else "mail.mt_comment",
        )

    async def activity_schedule(
        self,
        model: str,
        ids: list[int],
        *,
        activity_type_xmlid: str = "mail.mail_activity_data_todo",
        summary: str = "",
        note: str = "",
        date_deadline: str | None = None,
        user_id: int | None = None,
    ) -> Any:
        kwargs: dict[str, Any] = {"act_type_xmlid": activity_type_xmlid, "summary": summary, "note": note}
        if date_deadline:
            kwargs["date_deadline"] = date_deadline
        if user_id:
            kwargs["user_id"] = user_id
        await self.call(model, "activity_schedule", list(ids), **kwargs)
        return True


def _validate_order(order: str, fields: dict[str, Any]) -> str:
    parts = []
    for chunk in order.split(","):
        tokens = chunk.strip().split()
        if not tokens or len(tokens) > 2:
            raise ValueError(f"Orden no válido: {order!r}")
        name = tokens[0]
        direction = tokens[1].lower() if len(tokens) == 2 else "asc"
        if name != "id" and name not in fields:
            raise ValueError(f"No se puede ordenar por '{name}': el campo no existe.")
        if direction not in ("asc", "desc"):
            raise ValueError(f"Dirección de orden no válida: {direction!r}")
        parts.append(f"{name} {direction}")
    return ", ".join(parts)


def _group_value(spec: str, value: Any) -> Any:
    """Homogeneiza el valor de agrupación entre versiones.

    Odoo ≥ 18.2 (formatted_read_group) devuelve las fechas agrupadas como ``[valor, etiqueta]``; read_group
    devuelve sólo la etiqueta. Para fechas se devuelve siempre la etiqueta legible."""
    if ":" in spec and isinstance(value, (list, tuple)) and len(value) == 2 and isinstance(value[1], str):
        return value[1]
    return value
