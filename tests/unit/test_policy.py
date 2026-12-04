import pytest

from claude_odoo_connector.security import policy as pol
from claude_odoo_connector.security.policy import (
    SCOPE_READ,
    SCOPE_WRITE,
    ConfirmationMode,
    ConnectionPolicy,
    OperationKind,
    PolicyDenied,
)

RW = [SCOPE_READ, SCOPE_WRITE]
WRITABLE = ConnectionPolicy(allow_write=True, allow_delete=True)


def test_default_policy_is_read_only():
    p = ConnectionPolicy()
    pol.check_access(p, [SCOPE_READ], OperationKind.READ, "res.partner")
    with pytest.raises(PolicyDenied, match="SOLO LECTURA"):
        pol.check_access(p, RW, OperationKind.CREATE, "res.partner")


@pytest.mark.parametrize("model", ["ir.config_parameter", "res.users.apikeys", "ir.rule", "ir.attachment"])
def test_hard_blocked_models(model):
    with pytest.raises(PolicyDenied):
        pol.check_access(WRITABLE, RW, OperationKind.READ, model)


def test_hard_readonly_models():
    pol.check_access(WRITABLE, RW, OperationKind.READ, "res.users")
    with pytest.raises(PolicyDenied):
        pol.check_access(WRITABLE, RW, OperationKind.WRITE, "res.users")


def test_scope_read_only_token_cannot_write():
    with pytest.raises(PolicyDenied, match="odoo:write"):
        pol.check_access(WRITABLE, [SCOPE_READ], OperationKind.CREATE, "res.partner")


def test_delete_requires_flag_and_never_without_confirmation():
    p = ConnectionPolicy(allow_write=True)
    with pytest.raises(PolicyDenied):
        pol.check_access(p, RW, OperationKind.UNLINK, "res.partner", record_count=1)
    # Configurar "sin confirmación" para borrados se corrige siempre a confirmación expresa.
    assert ConnectionPolicy(confirm_unlink=ConfirmationMode.NONE).confirm_unlink != ConfirmationMode.NONE


def test_methods():
    pol.check_access(
        WRITABLE, RW, OperationKind.METHOD, "sale.order", method="action_confirm", record_count=1
    )
    for bad in ("unlink", "sudo", "_private", "write"):
        with pytest.raises(PolicyDenied):
            pol.check_access(WRITABLE, RW, OperationKind.METHOD, "sale.order", method=bad, record_count=1)
    with pytest.raises(PolicyDenied):
        pol.check_access(
            WRITABLE, RW, OperationKind.METHOD, "sale.order", method="action_cancel", record_count=1
        )


def test_allowed_and_blocked_model_lists():
    p = ConnectionPolicy(allowed_models=["crm.*", "res.partner"], blocked_models=["crm.team"])
    pol.check_access(p, RW, OperationKind.READ, "crm.lead")
    with pytest.raises(PolicyDenied):
        pol.check_access(p, RW, OperationKind.READ, "hr.employee")
    with pytest.raises(PolicyDenied):
        pol.check_access(p, RW, OperationKind.READ, "crm.team")


def test_max_records():
    with pytest.raises(PolicyDenied):
        pol.check_access(WRITABLE, RW, OperationKind.WRITE, "res.partner", record_count=10_000)


def test_sensitive_fields_and_strip():
    meta = {"name": {"type": "char"}, "password": {"type": "char"}, "image_1920": {"type": "binary"},
            "vat": {"type": "char"}}  # fmt: skip
    p = ConnectionPolicy(hidden_fields=["res.partner.vat"])
    with pytest.raises(PolicyDenied):
        pol.check_requested_fields("res.partner", ["name", "password"], meta, p)
    rows = [{"id": 1, "name": "A", "password": "x", "image_1920": "b64", "vat": "ES1"}]
    pol.strip_sensitive("res.partner", rows, meta, p)
    assert rows == [{"id": 1, "name": "A"}]


def test_x2many_commands():
    meta = {"tag_ids": {"type": "many2many"}}
    pol.check_write_values("res.partner", {"tag_ids": [(4, 1), (6, 0, [1, 2])]}, meta, WRITABLE)
    for cmd in ([(2, 1)], [(3, 1)], [(5,)]):
        with pytest.raises(PolicyDenied):
            pol.check_write_values("res.partner", {"tag_ids": cmd}, meta, WRITABLE)


def test_invalid_model_names():
    for bad in ("res partner", "../x", "", "a" * 200):
        with pytest.raises(PolicyDenied):
            pol.check_model_name(bad)
