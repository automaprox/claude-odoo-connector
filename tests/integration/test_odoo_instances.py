"""Pruebas de integración contra instancias reales de Odoo (17, 18, 19 y 20).

Se ejecutan sólo si existe el fichero .odoo-test-instances.env (creado por
scripts/dev/odoo-test-instances.sh up). Comando:  pytest -m integration
"""

from __future__ import annotations

import uuid
from pathlib import Path

import httpx
import pytest

from claude_odoo_connector.odoo.client import OdooClient
from claude_odoo_connector.odoo.errors import OdooAccessError, OdooAuthenticationError
from claude_odoo_connector.odoo.transports import OdooCredentials

ENV_FILE = Path(__file__).resolve().parents[2] / ".odoo-test-instances.env"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        not ENV_FILE.exists(), reason="sin instancias Odoo de prueba (.odoo-test-instances.env)"
    ),
]


def _env() -> dict[str, str]:
    if not ENV_FILE.exists():
        return {}
    pairs = (line.split("=", 1) for line in ENV_FILE.read_text().splitlines() if "=" in line)
    return {k.strip(): v.strip() for k, v in pairs}


ENV = _env()
VERSIONS = sorted({k.split("_")[2] for k in ENV if k.startswith("ODOO_TEST_") and k.endswith("_URL")})


def _creds(v: str, key: str | None = None) -> OdooCredentials:
    return OdooCredentials(url=ENV[f"ODOO_TEST_{v}_URL"], database=ENV[f"ODOO_TEST_{v}_DB"],
                           username=ENV[f"ODOO_TEST_{v}_USER"], api_key=key or ENV[f"ODOO_TEST_{v}_APIKEY"],
                           timeout=60)  # fmt: skip


@pytest.fixture
async def http():
    async with httpx.AsyncClient() as client:
        yield client


@pytest.mark.parametrize("version", VERSIONS)
async def test_connect_and_detect(http, version):
    client = OdooClient(_creds(version), http)
    info = await client.connect()
    assert info.version.major == int(version)
    assert info.transport == ("json2" if int(version) >= 19 else "jsonrpc")
    assert info.uid > 0


@pytest.mark.parametrize("version", VERSIONS)
async def test_reads_and_aggregates(http, version):
    client = OdooClient(_creds(version), http)
    await client.connect()
    assert await client.count("res.partner") > 0
    rows = await client.search_read("crm.lead", [["type", "=", "opportunity"]], ["name", "stage_id"], limit=5)
    assert rows and {"id", "name", "stage_id"} <= set(rows[0])
    fields = await client.fields("sale.order")
    assert "amount_total" in fields and "partner_id" in fields
    groups = await client.aggregate("crm.lead", [], ["stage_id"], ["expected_revenue:sum"])
    assert groups and {"group", "count", "measures"} <= set(groups[0])
    by_month = await client.aggregate("sale.order", [], ["date_order:month"], ["amount_total:sum"])
    assert all(isinstance(g["group"]["date_order:month"], (str, type(None))) for g in by_month)


@pytest.mark.parametrize("version", VERSIONS)
async def test_write_cycle(http, version):
    client = OdooClient(_creds(version), http)
    await client.connect()
    name = f"Prueba integración {uuid.uuid4().hex[:8]}"
    [pid] = await client.create("res.partner", [{"name": name, "city": "Almería"}])
    try:
        await client.write("res.partner", [pid], {"phone": "+34 950 000 000"})
        [row] = await client.read("res.partner", [pid], ["name", "phone"])
        assert row["phone"] == "+34 950 000 000"
        assert await client.message_post("res.partner", pid, "Nota de integración")
        await client.activity_schedule("res.partner", [pid], summary="Llamar", date_deadline="2030-01-01")
        assert (
            await client.count("mail.activity", [["res_model", "=", "res.partner"], ["res_id", "=", pid]])
            == 1
        )
    finally:
        assert await client.unlink("res.partner", [pid])
    assert await client.count("res.partner", [["id", "=", pid]]) == 0


async def test_invalid_api_key(http):
    v = VERSIONS[-1]
    client = OdooClient(_creds(v, key="clave-incorrecta"), http)
    with pytest.raises(OdooAuthenticationError):
        await client.connect()


@pytest.mark.skipif("ODOO_TEST_20_APIKEY_RO" not in ENV, reason="sin API key de solo lectura (Odoo 20)")
async def test_readonly_key_rejects_writes(http):
    client = OdooClient(_creds("20", key=ENV["ODOO_TEST_20_APIKEY_RO"]), http)
    await client.connect()
    assert await client.count("res.partner") > 0
    with pytest.raises(OdooAccessError):
        await client.create("res.partner", [{"name": "No debe crearse"}])
