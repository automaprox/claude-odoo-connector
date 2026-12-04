import pytest

from claude_odoo_connector.odoo.client import _group_value
from claude_odoo_connector.odoo.domain import DomainError, validate_domain, validate_fields
from claude_odoo_connector.odoo.errors import OdooAccessError, OdooValidationError, from_odoo_payload
from claude_odoo_connector.odoo.netguard import UnsafeUrlError, check_url_allowed, normalize_odoo_url
from claude_odoo_connector.odoo.transports import choose_transport
from claude_odoo_connector.odoo.versions import parse_version

FIELDS = {"name": {"type": "char"}, "city": {"type": "char"}, "partner_id": {"type": "many2one"}}


def test_parse_versions():
    v = parse_version({"server_version_info": [18, 0, 0, "final", 0, ""], "server_version": "18.0"})
    assert v.major == 18 and not v.has_json2 and not v.uses_formatted_read_group
    v = parse_version("saas~18.2")
    assert v.saas and v.uses_formatted_read_group
    assert parse_version("19.0").has_json2
    assert (
        parse_version("16.0").sale_order_has_done_state
        and not parse_version("17.0").sale_order_has_done_state
    )


def test_choose_transport():
    assert choose_transport("auto", 19) == "json2"
    assert choose_transport("auto", 17) == "jsonrpc"
    assert choose_transport("jsonrpc", 20) == "jsonrpc"


def test_domain_validation():
    assert validate_domain([["name", "ilike", "a"], "|", ["city", "=", "X"], ["city", "=", "Y"]], FIELDS)
    assert validate_domain([["partner_id.name", "ilike", "acme"]], FIELDS)
    with pytest.raises(DomainError, match="name"):
        validate_domain([["nombre", "=", "x"]], FIELDS, "res.partner")
    with pytest.raises(DomainError):
        validate_domain([["name", "drop table", "x"]], FIELDS)
    with pytest.raises(DomainError):
        validate_domain("[('name','=',1)]; import os", FIELDS)
    with pytest.raises(DomainError):
        validate_fields(["name", "ciudad"], FIELDS, "res.partner")


def test_group_value_normalization():
    assert _group_value("date_order:month", ["2026-11-01", "November 2026"]) == "November 2026"
    assert _group_value("date_order:month", "November 2026") == "November 2026"
    assert _group_value("stage_id", [1, "New"]) == [1, "New"]


def test_error_mapping():
    err = from_odoo_payload({"name": "odoo.exceptions.AccessError", "message": "No"}, 200)
    assert isinstance(err, OdooAccessError)
    err = from_odoo_payload({"name": "odoo.exceptions.ValidationError", "message": "Mal"}, 422)
    assert isinstance(err, OdooValidationError)


def test_url_normalization():
    assert normalize_odoo_url("https://ERP.example.com/web/") == "https://erp.example.com"
    assert normalize_odoo_url("https://erp.example.com/web#action=1") == "https://erp.example.com"
    assert normalize_odoo_url("https://erp.example.com/odoo/crm") == "https://erp.example.com"
    assert normalize_odoo_url("https://erp.example.com:8443/") == "https://erp.example.com:8443"
    for bad in ("ftp://erp.example.com", "https://user:pw@erp.example.com", "https://erp.example.com?db=x"):
        with pytest.raises(UnsafeUrlError):
            normalize_odoo_url(bad)


async def test_ssrf_guard():
    with pytest.raises(UnsafeUrlError):
        await check_url_allowed("https://127.0.0.1", allow_private=False, allow_http=False)
    with pytest.raises(UnsafeUrlError):
        await check_url_allowed("https://169.254.169.254", allow_private=False, allow_http=False)
    with pytest.raises(UnsafeUrlError):
        await check_url_allowed("http://10.0.0.5", allow_private=True, allow_http=False)
    assert await check_url_allowed("http://10.0.0.5", allow_private=True, allow_http=True)
