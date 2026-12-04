"""Registro de auditoría: qué se hizo, quién, sobre qué instancia/base de datos y con qué resultado."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import AuditLog
from ..db.session import session_scope
from ..security.policy import SENSITIVE_FIELD_RE

logger = logging.getLogger("coc.audit")
MAX_PARAM_CHARS = 4000


@dataclass
class Actor:
    type: str  # mcp | panel | system
    label: str
    user_id: int | None = None
    principal_key: str | None = None
    ip: str | None = None
    mcp_session: str | None = None


def redact(value: Any, depth: int = 0) -> Any:
    """Elimina secretos de los parámetros antes de guardarlos y recorta valores grandes."""
    if depth > 6:
        return "…"
    if isinstance(value, dict):
        return {
            k: ("[REDACTED]" if SENSITIVE_FIELD_RE.search(str(k)) else redact(v, depth + 1))
            for k, v in value.items()
        }
    if isinstance(value, list):
        out = [redact(v, depth + 1) for v in value[:50]]
        if len(value) > 50:
            out.append(f"… (+{len(value) - 50})")
        return out
    if isinstance(value, str) and len(value) > 500:
        return value[:500] + "…"
    return value


def _compact(params: dict[str, Any] | None) -> dict[str, Any] | None:
    if params is None:
        return None
    params = redact(params)
    raw = json.dumps(params, default=str, ensure_ascii=False)
    if len(raw) > MAX_PARAM_CHARS:
        return {"truncated": raw[:MAX_PARAM_CHARS]}
    return json.loads(raw)


async def record(
    actor: Actor,
    action: str,
    category: str,
    status: str,
    *,
    connection: Any = None,
    model: str | None = None,
    record_ids: list[int] | None = None,
    params: dict[str, Any] | None = None,
    message: str | None = None,
    duration_ms: int | None = None,
    session: AsyncSession | None = None,
) -> None:
    entry = AuditLog(
        actor_type=actor.type,
        actor_label=actor.label[:255],
        user_id=actor.user_id,
        principal_key=actor.principal_key,
        connection_id=getattr(connection, "id", None),
        connection_label=getattr(connection, "name", None),
        database=getattr(connection, "database", None),
        action=action,
        category=category,
        model=model,
        record_ids=list(record_ids)[:200] if record_ids else None,
        params=_compact(params),
        status=status,
        message=(message or "")[:4000] or None,
        duration_ms=duration_ms,
        ip=actor.ip,
        mcp_session=actor.mcp_session,
    )
    logger.info(
        "audit action=%s status=%s actor=%s connection=%s model=%s",
        action,
        status,
        actor.label,
        entry.connection_label,
        model,
    )
    try:
        if session is not None:
            session.add(entry)
            await session.flush()
        else:
            async with session_scope() as s:
                s.add(entry)
    except Exception:  # la auditoría nunca debe tumbar la operación, pero sí quedar registrada en logs
        logger.exception("No se pudo guardar el registro de auditoría")
