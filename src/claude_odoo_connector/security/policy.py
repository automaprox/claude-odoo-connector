"""Políticas de acceso por instancia y reglas de seguridad no configurables.

Capas (todas deben permitir la operación):

1. Reglas globales fijas (este módulo): modelos y campos sensibles que NUNCA se exponen o
   modifican, métodos peligrosos bloqueados. No se pueden cambiar desde el panel ni desde MCP.
2. Ámbitos (scopes) de la credencial MCP: ``odoo:read`` / ``odoo:write``.
3. Política de la instancia (panel): solo lectura o lectura/escritura, listas de modelos y
   métodos permitidos, borrado, límites y modo de confirmación por tipo de operación.
4. Permisos del propio usuario de Odoo (ACL y reglas de registro), aplicados por Odoo.

Ninguna herramienta MCP permite modificar estas políticas: los datos que lleguen desde Odoo (o
desde el chat) no pueden alterar las reglas del conector.
"""

from __future__ import annotations

import fnmatch
import re
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator

SCOPE_READ = "odoo:read"
SCOPE_WRITE = "odoo:write"
ALL_SCOPES = [SCOPE_READ, SCOPE_WRITE]

# Modelos que nunca se leen ni escriben (contienen secretos o configuran la seguridad de Odoo).
HARD_BLOCKED_MODELS = [
    "res.users.apikeys", "res.users.apikeys.*", "res.users.identitycheck", "res.users.deletion",
    "ir.config_parameter", "ir.mail_server", "fetchmail.server", "auth_totp.device", "auth.totp.*",
    "iap.account", "payment.provider", "payment.token", "google.*", "microsoft.*", "ir.cron",
    "ir.actions.server", "base.automation", "ir.rule", "ir.model.access", "ir.logging",
    "ir.profile", "ir.attachment", "bus.bus", "res.device*", "auth.passkey*",
]  # fmt: skip

# Modelos que se pueden leer pero nunca modificar desde el conector.
HARD_READONLY_MODELS = [
    "ir.*", "res.users", "res.users.*", "res.groups", "res.groups.*", "res.company", "base.*",
    "mail.message", "mail.followers", "account.account", "account.journal", "account.tax",
    "account.fiscal.position", "res.currency", "res.currency.rate",
]  # fmt: skip

# Métodos que nunca se pueden invocar mediante call_method.
HARD_BLOCKED_METHODS = {
    "unlink", "write", "create", "read", "search", "search_read", "sudo", "with_user", "with_context",
    "with_company", "browse", "exists", "check_access", "check_access_rights", "check_access_rule",
    "button_immediate_install", "button_install", "button_uninstall", "button_immediate_uninstall",
    "button_upgrade", "button_immediate_upgrade", "module_uninstall", "export_data", "load",
    "fields_get", "web_read", "web_save", "toggle_debug", "action_reset_password", "preference_save",
    "change_password", "set_password", "unlink_all", "invalidate_cache", "message_subscribe",
}  # fmt: skip

SENSITIVE_FIELD_RE = re.compile(
    r"(password|passwd|secret|api_?key|token|totp|signup_|oauth|private_key|credential)", re.IGNORECASE
)
NEVER_READ_FIELD_TYPES = {"binary"}

DEFAULT_ALLOWED_METHODS = [
    "action_confirm", "action_post", "action_set_won_rainbowman", "action_set_won", "action_set_lost",
    "action_archive", "action_unarchive", "copy", "action_feedback", "action_done", "action_assign",
    "button_confirm", "action_draft", "button_draft",
]  # fmt: skip


class ConfirmationMode(StrEnum):
    NONE = "none"  # se ejecuta directamente
    CHAT = "chat"  # Claude debe pedir confirmación expresa al usuario y llamar a confirm_operation
    PANEL = "panel"  # un usuario del panel debe aprobar la operación


class OperationKind(StrEnum):
    READ = "read"
    CREATE = "create"
    WRITE = "write"
    UNLINK = "unlink"
    METHOD = "method"
    MESSAGE = "message"
    ACTIVITY = "activity"


class ConnectionPolicy(BaseModel):
    allow_write: bool = Field(False, description="Si es falso la instancia es de solo lectura.")
    allow_delete: bool = Field(
        False, description="Permite eliminar registros (siempre requiere confirmación)."
    )
    allowed_models: list[str] = Field(default_factory=list, description="Vacío = todos (salvo bloqueados).")
    blocked_models: list[str] = Field(default_factory=list)
    writable_models: list[str] = Field(default_factory=list, description="Vacío = todos los legibles.")
    allowed_methods: list[str] = Field(default_factory=lambda: list(DEFAULT_ALLOWED_METHODS))
    hidden_fields: list[str] = Field(
        default_factory=list, description="Formato modelo.campo; admite comodines."
    )
    confirm_create: ConfirmationMode = ConfirmationMode.CHAT
    confirm_write: ConfirmationMode = ConfirmationMode.CHAT
    confirm_unlink: ConfirmationMode = ConfirmationMode.PANEL
    confirm_method: ConfirmationMode = ConfirmationMode.CHAT
    confirm_message: ConfirmationMode = ConfirmationMode.NONE
    confirm_activity: ConfirmationMode = ConfirmationMode.NONE
    max_read_limit: int = Field(500, ge=1, le=5000)
    max_write_records: int = Field(50, ge=1, le=1000)

    @field_validator(
        "allowed_models", "blocked_models", "writable_models", "allowed_methods", "hidden_fields"
    )
    @classmethod
    def _clean_list(cls, v: list[str]) -> list[str]:
        return sorted({x.strip() for x in v if x and x.strip()})

    @field_validator("confirm_unlink")
    @classmethod
    def _unlink_needs_confirmation(cls, v: ConfirmationMode) -> ConfirmationMode:
        # Las operaciones destructivas siempre requieren confirmación expresa.
        return ConfirmationMode.CHAT if v == ConfirmationMode.NONE else v

    @classmethod
    def from_db(cls, data: dict[str, Any] | None) -> ConnectionPolicy:
        return cls.model_validate(data or {})

    def confirmation_for(self, kind: OperationKind) -> ConfirmationMode:
        return {
            OperationKind.CREATE: self.confirm_create,
            OperationKind.WRITE: self.confirm_write,
            OperationKind.UNLINK: self.confirm_unlink,
            OperationKind.METHOD: self.confirm_method,
            OperationKind.MESSAGE: self.confirm_message,
            OperationKind.ACTIVITY: self.confirm_activity,
        }.get(kind, ConfirmationMode.NONE)


class PolicyDenied(Exception):
    def __init__(self, message: str, code: str = "policy_denied"):
        super().__init__(message)
        self.message = message
        self.code = code


def _match(model: str, patterns: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(model, p) for p in patterns)


_MODEL_RE = re.compile(r"^[a-z0-9_]+(\.[a-z0-9_]+)*$")
_METHOD_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def check_model_name(model: str) -> None:
    if not isinstance(model, str) or not _MODEL_RE.match(model) or len(model) > 128:
        raise PolicyDenied(f"Nombre de modelo no válido: {model!r}", "invalid_model")


def check_access(
    policy: ConnectionPolicy,
    scopes: list[str] | set[str],
    kind: OperationKind,
    model: str,
    method: str | None = None,
    record_count: int = 0,
) -> None:
    """Lanza ``PolicyDenied`` si la operación no está permitida por alguna de las capas."""
    check_model_name(model)
    if _match(model, HARD_BLOCKED_MODELS):
        raise PolicyDenied(
            f"El modelo '{model}' está protegido y no es accesible desde el conector.", "hard_blocked"
        )
    if policy.allowed_models and not _match(model, policy.allowed_models):
        raise PolicyDenied(
            f"El modelo '{model}' no está en la lista de modelos permitidos de esta instancia."
        )
    if _match(model, policy.blocked_models):
        raise PolicyDenied(f"El modelo '{model}' está bloqueado en la política de esta instancia.")

    if kind == OperationKind.READ:
        if SCOPE_READ not in scopes and SCOPE_WRITE not in scopes:
            raise PolicyDenied("La credencial MCP no tiene permiso de lectura.", "scope")
        return

    # --- operaciones de escritura ---
    if SCOPE_WRITE not in scopes:
        raise PolicyDenied(
            "La credencial MCP utilizada sólo tiene permiso de lectura (falta 'odoo:write').", "scope"
        )
    if not policy.allow_write:
        raise PolicyDenied("Esta instancia está configurada en modo SOLO LECTURA.", "read_only")
    if _match(model, HARD_READONLY_MODELS) and kind not in (OperationKind.MESSAGE, OperationKind.ACTIVITY):
        raise PolicyDenied(
            f"El modelo '{model}' es de solo lectura para el conector por seguridad.", "hard_readonly"
        )
    if policy.writable_models and not _match(model, policy.writable_models):
        if kind not in (OperationKind.MESSAGE, OperationKind.ACTIVITY):
            raise PolicyDenied(f"La política no permite modificar el modelo '{model}'.")
    if kind == OperationKind.UNLINK and not policy.allow_delete:
        raise PolicyDenied(
            "La eliminación de registros está desactivada en esta instancia.", "delete_disabled"
        )
    if record_count > policy.max_write_records:
        raise PolicyDenied(
            f"La operación afecta a {record_count} registros y el máximo permitido es {policy.max_write_records}.",
            "too_many_records",
        )
    if kind == OperationKind.METHOD:
        if not method or not _METHOD_RE.match(method):
            raise PolicyDenied(f"Nombre de método no válido: {method!r}", "invalid_method")
        if method in HARD_BLOCKED_METHODS:
            raise PolicyDenied(f"El método '{method}' no puede invocarse desde el conector.", "hard_blocked")
        allowed = policy.allowed_methods
        if not any(
            fnmatch.fnmatchcase(method, p) or fnmatch.fnmatchcase(f"{model}.{method}", p) for p in allowed
        ):
            raise PolicyDenied(
                f"El método '{method}' no está en la lista de acciones permitidas de esta instancia.",
                "method_not_allowed",
            )


def is_sensitive_field(model: str, name: str, meta: dict[str, Any] | None, policy: ConnectionPolicy) -> bool:
    if SENSITIVE_FIELD_RE.search(name):
        return True
    if meta and meta.get("type") in NEVER_READ_FIELD_TYPES:
        return True
    return _match(f"{model}.{name}", policy.hidden_fields)


def allowed_field_names(model: str, fields_meta: dict[str, Any], policy: ConnectionPolicy) -> set[str]:
    return {n for n, m in fields_meta.items() if not is_sensitive_field(model, n, m, policy)}


def check_requested_fields(
    model: str, requested: list[str], fields_meta: dict[str, Any], policy: ConnectionPolicy
):
    blocked = [
        f
        for f in requested
        if is_sensitive_field(model, f.split(".", 1)[0], fields_meta.get(f.split(".", 1)[0]), policy)
    ]
    if blocked:
        raise PolicyDenied(
            f"Campos protegidos o binarios no accesibles: {', '.join(blocked)}", "sensitive_field"
        )


def check_write_values(
    model: str, values: dict[str, Any], fields_meta: dict[str, Any], policy: ConnectionPolicy
):
    check_requested_fields(model, list(values.keys()), fields_meta, policy)
    for name in values:
        meta = fields_meta.get(name) or {}
        if meta.get("type") in ("one2many", "many2many"):
            _check_x2many_commands(values[name], name)


def _check_x2many_commands(value: Any, field: str) -> None:
    """Sólo se permiten comandos x2many no destructivos: (4, id) enlazar, (6, 0, ids) reemplazar, (0, 0, vals)."""
    if not isinstance(value, list):
        raise PolicyDenied(f"El campo '{field}' requiere una lista de comandos x2many.", "invalid_value")
    for cmd in value:
        if isinstance(cmd, int):
            continue
        if not isinstance(cmd, (list, tuple)) or not cmd:
            raise PolicyDenied(f"Comando x2many no válido en '{field}'.", "invalid_value")
        if cmd[0] not in (0, 4, 6):
            raise PolicyDenied(
                f"Comando x2many {cmd[0]} no permitido en '{field}' (sólo 0=crear, 4=enlazar, 6=reemplazar).",
                "invalid_value",
            )


def strip_sensitive(
    model: str, rows: list[dict[str, Any]], fields_meta: dict[str, Any], policy: ConnectionPolicy
):
    """Elimina de los resultados cualquier campo sensible (defensa en profundidad)."""
    for row in rows:
        for key in list(row.keys()):
            if key in ("id", "display_name"):
                continue
            if is_sensitive_field(model, key, fields_meta.get(key), policy):
                row.pop(key, None)
    return rows
