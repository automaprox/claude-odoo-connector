"""Operaciones pendientes de confirmación (en el chat o en el panel)."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..db.models import Connection, PendingOperation

CHAT_TTL = timedelta(minutes=15)
PANEL_TTL = timedelta(hours=24)


def payload_hash(connection_id: int, kind: str, model: str, payload: dict[str, Any]) -> str:
    raw = json.dumps([connection_id, kind, model, payload], sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


async def create_pending(
    session: AsyncSession,
    *,
    principal_key: str,
    actor_label: str,
    connection: Connection,
    kind: str,
    model: str,
    payload: dict[str, Any],
    summary: str,
    mode: str,
) -> PendingOperation:
    op = PendingOperation(
        principal_key=principal_key,
        actor_label=actor_label,
        connection_id=connection.id,
        kind=kind,
        model=model,
        payload=payload,
        payload_hash=payload_hash(connection.id, kind, model, payload),
        summary=summary,
        mode=mode,
        expires_at=datetime.now(UTC) + (CHAT_TTL if mode == "chat" else PANEL_TTL),
    )
    session.add(op)
    await session.flush()
    return op


async def expire_old(session: AsyncSession) -> None:
    await session.execute(
        update(PendingOperation)
        .where(PendingOperation.status == "pending", PendingOperation.expires_at < datetime.now(UTC))
        .values(status="expired")
    )


def is_expired(op: PendingOperation) -> bool:
    return _aware(op.expires_at) < datetime.now(UTC)


def integrity_ok(op: PendingOperation) -> bool:
    return op.payload_hash == payload_hash(op.connection_id, op.kind, op.model, op.payload)


async def list_pending(session: AsyncSession, principal_key: str | None = None, mode: str | None = None):
    await expire_old(session)
    stmt = (
        select(PendingOperation)
        .where(PendingOperation.status == "pending")
        .order_by(PendingOperation.created_at)
    )
    if principal_key:
        stmt = stmt.where(PendingOperation.principal_key == principal_key)
    if mode:
        stmt = stmt.where(PendingOperation.mode == mode)
    return list((await session.execute(stmt)).scalars())
