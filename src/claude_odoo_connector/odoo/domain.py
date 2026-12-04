"""Validación de dominios de búsqueda de Odoo antes de enviarlos.

Se comprueba la estructura (notación polaca con ``&``, ``|``, ``!``), los operadores y que el primer
segmento de cada ruta de campo exista en el modelo. Así los errores llegan a Claude con mensajes
claros (y sugerencias) en lugar de trazas de Odoo, y se evita enviar estructuras arbitrarias.
"""

from __future__ import annotations

import difflib
import json
from typing import Any

OPERATORS = {
    "=", "!=", ">", ">=", "<", "<=", "=?", "=like", "like", "not like", "ilike", "not ilike",
    "=ilike", "in", "not in", "child_of", "parent_of", "any", "not any",
}  # fmt: skip
LOGICAL = {"&", "|", "!"}
MAX_TERMS = 200


class DomainError(ValueError):
    pass


def coerce_domain(domain: Any) -> list:
    if domain is None or domain == "":
        return []
    if isinstance(domain, str):
        try:
            domain = json.loads(domain)
        except ValueError as exc:
            raise DomainError(
                'El dominio debe ser una lista JSON, p. ej. [["name", "ilike", "acme"]].'
            ) from exc
    if isinstance(domain, tuple):
        domain = list(domain)
    if not isinstance(domain, list):
        raise DomainError("El dominio debe ser una lista de condiciones.")
    return domain


def suggest(name: str, candidates: list[str] | set[str], n: int = 5) -> list[str]:
    return difflib.get_close_matches(name, list(candidates), n=n, cutoff=0.55)


def _check_value(value: Any, depth: int = 0) -> None:
    if depth > 3:
        raise DomainError("Valor de dominio demasiado anidado.")
    if value is None or isinstance(value, (str, int, float, bool)):
        return
    if isinstance(value, (list, tuple)):
        if len(value) > 5000:
            raise DomainError("Demasiados valores en una condición 'in' (máximo 5000).")
        for v in value:
            _check_value(v, depth + 1)
        return
    raise DomainError(f"Tipo de valor no admitido en el dominio: {type(value).__name__}")


def validate_domain(domain: Any, fields: dict[str, Any] | None = None, model: str = "") -> list:
    """Devuelve el dominio normalizado o lanza ``DomainError``.

    ``fields`` es el resultado de ``fields_get`` del modelo; si se indica, se comprueba que los
    campos existen.
    """
    domain = coerce_domain(domain)
    if len(domain) > MAX_TERMS:
        raise DomainError(f"El dominio tiene demasiadas condiciones (máximo {MAX_TERMS}).")
    normalized: list = []
    for term in domain:
        if isinstance(term, str):
            if term not in LOGICAL:
                raise DomainError(f"Operador lógico no válido: {term!r}. Usa '&', '|' o '!'.")
            normalized.append(term)
            continue
        if isinstance(term, bool) and term in (True, False):  # TRUE_LEAF/FALSE_LEAF no se aceptan
            raise DomainError("Condición no válida en el dominio.")
        if not isinstance(term, (list, tuple)) or len(term) != 3:
            raise DomainError(f"Cada condición debe ser [campo, operador, valor]; recibido: {term!r}")
        field, op, value = term
        if not isinstance(field, str) or not field:
            raise DomainError(f"Nombre de campo no válido: {field!r}")
        if not isinstance(op, str) or op.lower() not in OPERATORS:
            raise DomainError(
                f"Operador no válido: {op!r}. Operadores admitidos: {', '.join(sorted(OPERATORS))}"
            )
        op = op.lower()
        if op in ("any", "not any"):
            value = coerce_domain(value)
            validate_domain(value)  # estructura; los campos del submodelo no se validan aquí
        else:
            _check_value(value)
        if fields is not None:
            root = field.split(".", 1)[0]
            if root != "id" and root not in fields:
                hint = suggest(root, fields.keys())
                extra = f" ¿Quizás: {', '.join(hint)}?" if hint else ""
                raise DomainError(f"El campo '{root}' no existe en {model or 'el modelo'}.{extra}")
        normalized.append([field, op, value])
    return normalized


def validate_fields(requested: list[str] | None, fields: dict[str, Any], model: str) -> list[str]:
    if not requested:
        return []
    unknown = [f for f in requested if f.split(".", 1)[0] not in fields and f != "id"]
    if unknown:
        parts = []
        for f in unknown:
            hint = suggest(f, fields.keys(), 3)
            parts.append(f"'{f}'" + (f" (¿{', '.join(hint)}?)" if hint else ""))
        raise DomainError(f"Campos inexistentes en {model}: {', '.join(parts)}")
    return list(dict.fromkeys(requested))
