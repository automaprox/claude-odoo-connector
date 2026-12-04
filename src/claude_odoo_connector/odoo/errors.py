"""Errores normalizados de Odoo, independientes del transporte utilizado."""

from __future__ import annotations


class OdooError(Exception):
    """Error genérico al comunicarse con Odoo."""

    kind = "odoo_error"

    def __init__(self, message: str, *, exception_name: str | None = None, status: int | None = None):
        super().__init__(message)
        self.message = message
        self.exception_name = exception_name
        self.status = status

    def to_dict(self) -> dict:
        return {"error": self.kind, "message": self.message, "odoo_exception": self.exception_name}


class OdooConnectionError(OdooError):
    kind = "connection_error"


class OdooAuthenticationError(OdooError):
    kind = "authentication_error"


class OdooAccessError(OdooError):
    kind = "access_denied"


class OdooNotFoundError(OdooError):
    kind = "not_found"


class OdooValidationError(OdooError):
    kind = "validation_error"


class OdooMissingRecordError(OdooError):
    kind = "missing_record"


_EXCEPTION_MAP: dict[str, type[OdooError]] = {
    "odoo.exceptions.AccessDenied": OdooAuthenticationError,
    "odoo.exceptions.AccessError": OdooAccessError,
    "odoo.exceptions.MissingError": OdooMissingRecordError,
    "odoo.exceptions.UserError": OdooValidationError,
    "odoo.exceptions.ValidationError": OdooValidationError,
    "odoo.exceptions.RedirectWarning": OdooValidationError,
    "builtins.ValueError": OdooValidationError,
    "builtins.KeyError": OdooValidationError,
    "builtins.TypeError": OdooValidationError,
    "werkzeug.exceptions.NotFound": OdooNotFoundError,
    "werkzeug.exceptions.UnprocessableEntity": OdooValidationError,
    "werkzeug.exceptions.Unauthorized": OdooAuthenticationError,
    "werkzeug.exceptions.Forbidden": OdooAccessError,
    "odoo.http.SessionExpiredException": OdooAuthenticationError,
    # Odoo 20+: las API keys de solo lectura (prefijo ro_) usan una transacción de solo lectura.
    "psycopg2.errors.ReadOnlySqlTransaction": OdooAccessError,
}


def _clean_message(message: str | None) -> str:
    if not message:
        return "Error desconocido de Odoo"
    message = message.strip()
    # Nunca devolvemos trazas completas: sólo la primera parte significativa.
    if len(message) > 1500:
        message = message[:1500] + "…"
    return message


def from_odoo_payload(data: dict | None, status: int | None = None) -> OdooError:
    """Construye la excepción adecuada a partir del cuerpo de error de Odoo (JSON-RPC o JSON-2)."""
    data = data or {}
    name = data.get("name") or ""
    message = data.get("message") or ""
    if not message and data.get("arguments"):
        message = str(data["arguments"][0])
    cls = _EXCEPTION_MAP.get(name)
    if cls is None:
        if status == 404:
            cls = OdooNotFoundError
        elif status in (401,):
            cls = OdooAuthenticationError
        elif status in (403,):
            cls = OdooAccessError
        elif status in (400, 422):
            cls = OdooValidationError
        else:
            cls = OdooError
    # El modelo inexistente llega como UserError/KeyError con este texto en JSON-RPC.
    if name == "psycopg2.errors.ReadOnlySqlTransaction":
        message = "La API key de Odoo es de solo lectura: Odoo ha rechazado la modificación."
    if "does not exist" in message.lower() and ("model" in message.lower() or "object" in message.lower()):
        cls = OdooNotFoundError
    return cls(_clean_message(message), exception_name=name or None, status=status)
