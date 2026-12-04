"""Flujo MCP completo (panel → token → sesión MCP → herramientas) contra una instancia Odoo real."""

from __future__ import annotations

import json
import re

import pytest

from tests.conftest import csrf_of
from tests.integration.test_odoo_instances import ENV, ENV_FILE, VERSIONS

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not ENV_FILE.exists(), reason="sin instancias Odoo de prueba"),
]
PASSWORD = "Prueba-Segura-2026"


class Mcp:
    def __init__(self, client, token):
        self.client, self.headers, self.n = client, {
            "Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json"}, 0  # fmt: skip
        r = self._post(
            {
                "jsonrpc": "2.0",
                "id": 0,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "pytest", "version": "1"},
                },
            }
        )
        if r.headers.get("mcp-session-id"):
            self.headers["mcp-session-id"] = r.headers["mcp-session-id"]
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _post(self, payload):
        return self.client.post("/mcp", content=json.dumps(payload), headers=self.headers)

    def call(self, name, **args):
        self.n += 1
        r = self._post(
            {
                "jsonrpc": "2.0",
                "id": self.n,
                "method": "tools/call",
                "params": {"name": name, "arguments": args},
            }
        )
        assert r.status_code == 200, r.text
        body = r.text
        if "data:" in body:  # respuesta SSE
            body = [line[5:].strip() for line in body.splitlines() if line.startswith("data:")][-1]
        result = json.loads(body)["result"]
        text = "".join(c.get("text", "") for c in result["content"])
        if result.get("isError"):
            return {"error": text}
        return json.loads(text)


@pytest.fixture
def odoo_settings(settings):
    return settings.model_copy(update={"odoo_allow_private_networks": True, "odoo_allow_insecure_http": True})


@pytest.fixture
def mcp(odoo_settings):
    import asyncio

    from fastapi.testclient import TestClient
    from sqlalchemy.ext.asyncio import create_async_engine

    from claude_odoo_connector.db.models import Base
    from claude_odoo_connector.main import create_app
    from claude_odoo_connector.state import get_state

    async def schema():
        engine = create_async_engine(odoo_settings.database_url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(schema())
    with TestClient(create_app(odoo_settings), base_url="http://localhost") as c:
        page = c.get("/setup")
        c.post("/setup", data={"csrf_token": csrf_of(page.text), "setup_code": get_state().setup_code, "name": "A",
                               "email": "admin@example.com", "password": PASSWORD, "password2": PASSWORD})  # fmt: skip
        for v in VERSIONS:
            page = c.get("/connections/new")
            r = c.post("/connections/new", data={
                "csrf_token": csrf_of(page.text), "name": f"Odoo {v}", "url": ENV[f"ODOO_TEST_{v}_URL"],
                "database": ENV[f"ODOO_TEST_{v}_DB"], "username": ENV[f"ODOO_TEST_{v}_USER"],
                "api_key": ENV[f"ODOO_TEST_{v}_APIKEY"], "declared_version": "auto", "transport": "auto",
                "verify_tls": "on"})  # fmt: skip
            assert "Conexión correcta" in r.text, r.text[-2000:]
            cid = re.search(r"/connections/(\d+)", str(r.url)).group(1)
            page = c.get(f"/connections/{cid}")
            c.post(f"/connections/{cid}/policy", data={"csrf_token": csrf_of(page.text), "allow_write": "on",
                   "confirm_create": "chat", "confirm_write": "chat", "confirm_unlink": "panel",
                   "confirm_method": "chat", "confirm_message": "none", "confirm_activity": "none",
                   "max_read_limit": "500", "max_write_records": "50",
                   "allowed_methods": re.search(r'name="allowed_methods"[^>]*>([^<]*)<', page.text).group(1)})  # fmt: skip
        page = c.get("/access")
        r = c.post("/access/tokens", data={"csrf_token": csrf_of(page.text), "name": "t", "all_connections": "on",
                                           "write": "on", "expires_days": "30"})  # fmt: skip
        token = r.text.split('id="tok">')[1].split("<")[0].strip()
        yield Mcp(c, token)


def test_mcp_tools_against_all_versions(mcp):
    listed = mcp.call("list_instances")["instances"]
    assert len(listed) == len(VERSIONS)
    assert "error" in mcp.call("search_records", model="res.partner")  # varias instancias: hay que elegir
    for inst in listed:
        sel = mcp.call("select_instance", instance=inst["name"], reason="pytest")
        assert sel["database"] == inst["database"]
        assert mcp.call("count_records", model="crm.lead")["count"] > 0
        agg = mcp.call(
            "aggregate_records", model="sale.order", group_by=["partner_id"], measures=["amount_total:sum"]
        )
        assert agg["groups"]

        # Protección de instancia: una escritura dirigida a otra instancia se rechaza.
        other = next(i for i in listed if i["instance"] != inst["instance"])
        err = mcp.call(
            "create_records", instance=other["instance"], model="res.partner", records=[{"name": "X"}]
        )
        assert "Protección de instancia" in err["error"]

        # Ciclo crear → confirmar → modificar → confirmar
        pending = mcp.call("create_records", instance=inst["instance"], model="res.partner",
                           records=[{"name": "Cliente pytest MCP"}])  # fmt: skip
        assert pending["status"] == "confirmation_required"
        done = mcp.call("confirm_operation", operation_id=pending["operation_id"], user_confirmation="sí")
        [pid] = done["result"]["created_ids"]
        upd = mcp.call("update_records", instance=inst["instance"], model="res.partner", ids=[pid],
                       values={"city": "Almería"})  # fmt: skip
        mcp.call("confirm_operation", operation_id=upd["operation_id"], user_confirmation="sí")
        rec = mcp.call("get_records", model="res.partner", ids=[pid], fields=["city"])
        assert rec["records"][0]["city"] == "Almería"
        # El borrado está desactivado por política
        assert "error" in mcp.call(
            "delete_records", instance=inst["instance"], model="res.partner", ids=[pid]
        )
        # Archivar sí está permitido (acción de negocio autorizada)
        arch = mcp.call(
            "execute_action",
            instance=inst["instance"],
            model="res.partner",
            ids=[pid],
            method="action_archive",
        )
        assert (
            mcp.call("confirm_operation", operation_id=arch["operation_id"], user_confirmation="sí")["status"]
            == "executed"
        )
