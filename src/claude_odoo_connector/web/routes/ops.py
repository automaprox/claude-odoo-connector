"""Panel de control, aprobaciones de operaciones y registro de auditoría."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...audit.service import record
from ...db.models import AuditLog, Connection, GeneratedReport, McpToken, OAuthGrant, PendingOperation, User
from ...db.session import get_session
from ...operations.executor import execute_operation
from ...operations.service import integrity_ok, is_expired, list_pending
from ...security import policy as pol
from ...security.policy import OperationKind, PolicyDenied
from ...state import get_state
from ..deps import current_user, flash, panel_actor, redirect, render, require_role, verify_csrf

router = APIRouter()
PAGE = 50


@router.get("/")
async def dashboard(
    request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    since = datetime.now(UTC) - timedelta(hours=24)

    async def count(stmt):
        return (await session.execute(stmt)).scalar_one()

    stats = {
        "connections": await count(select(func.count()).select_from(Connection)),
        "connections_error": await count(select(func.count()).select_from(Connection).where(Connection.status == "error")),
        "tokens": await count(select(func.count()).select_from(McpToken).where(McpToken.revoked_at.is_(None))),
        "grants": await count(select(func.count()).select_from(OAuthGrant).where(OAuthGrant.revoked_at.is_(None))),
        "ops_24h": await count(select(func.count()).select_from(AuditLog).where(AuditLog.ts >= since,
                                                                               AuditLog.actor_type == "mcp")),
        "writes_24h": await count(select(func.count()).select_from(AuditLog).where(
            AuditLog.ts >= since, AuditLog.category == "write", AuditLog.status == "ok")),
        "errors_24h": await count(select(func.count()).select_from(AuditLog).where(
            AuditLog.ts >= since, AuditLog.status.in_(["error", "denied"]))),
        "reports": await count(select(func.count()).select_from(GeneratedReport)),
    }  # fmt: skip
    connections = (await session.execute(select(Connection).order_by(Connection.name))).scalars().all()
    recent = (await session.execute(select(AuditLog).order_by(AuditLog.ts.desc()).limit(12))).scalars().all()
    return await render(
        request, "dashboard.html", user, session, stats=stats, connections=connections, recent=recent
    )


# ----------------------------------------------------------------------------- aprobaciones
@router.get("/approvals")
async def approvals(
    request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    pending = await list_pending(session, mode="panel")
    history = (await session.execute(
        select(PendingOperation).where(PendingOperation.status != "pending")
        .order_by(PendingOperation.created_at.desc()).limit(30))).scalars().all()  # fmt: skip
    return await render(request, "approvals.html", user, session, pending=pending, history=history)


@router.post("/approvals/{op_id}")
async def decide(op_id: str, request: Request, user: User = Depends(require_role("operator")),
                 session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    op = await session.get(PendingOperation, op_id)
    if op is None:
        raise HTTPException(404)
    actor = panel_actor(request, user)
    if op.status != "pending" or op.mode != "panel":
        flash(request, "La operación ya no está pendiente.", "error")
        return redirect("/approvals")
    now = datetime.now(UTC)
    op.decided_by, op.decided_at = user.email, now
    if form.get("decision") != "approve":
        op.status = "rejected"
        await record(actor, f"reject_{op.kind}", "write", "denied", connection=op.connection, model=op.model,
                     params={"operation_id": op.id}, session=session)  # fmt: skip
        flash(request, "Operación rechazada.")
        return redirect("/approvals")
    if is_expired(op) or not integrity_ok(op):
        op.status = "expired" if is_expired(op) else "failed"
        flash(request, "La operación ha caducado o no supera la verificación de integridad.", "error")
        return redirect("/approvals")
    conn = op.connection
    try:
        count = len(op.payload.get("ids") or op.payload.get("values") or [1])
        policy = pol.ConnectionPolicy.from_db(conn.policy)
        # Se revalida la política vigente (con los ámbitos de escritura del operador que aprueba).
        pol.check_access(policy, [pol.SCOPE_READ, pol.SCOPE_WRITE], OperationKind(op.kind), op.model,
                         method=op.payload.get("method"), record_count=count)  # fmt: skip
        result = await execute_operation(get_state().registry.client_for(conn), op.kind, op.model, op.payload)
    except PolicyDenied as exc:
        op.status, op.result = "failed", {"error": exc.message}
        flash(request, f"No se puede ejecutar: {exc.message}", "error")
    except Exception as exc:  # noqa: BLE001
        op.status, op.result = "failed", {"error": getattr(exc, "message", str(exc))[:1000]}
        await record(actor, f"approve_{op.kind}", "write", "error", connection=conn, model=op.model,
                     params={"operation_id": op.id}, message=str(exc), session=session)  # fmt: skip
        flash(request, f"Error al ejecutar en Odoo: {op.result['error']}", "error")
    else:
        op.status, op.result = "executed", result
        await record(actor, f"approve_{op.kind}", "write", "ok", connection=conn, model=op.model,
                     record_ids=op.payload.get("ids"), params={"operation_id": op.id}, session=session)  # fmt: skip
        flash(request, "Operación aprobada y ejecutada en Odoo.")
    return redirect("/approvals")


# ----------------------------------------------------------------------------- auditoría
def _audit_query(params):
    stmt = select(AuditLog)
    if params.get("connection"):
        stmt = stmt.where(AuditLog.connection_id == int(params["connection"]))
    if params.get("status"):
        stmt = stmt.where(AuditLog.status == params["status"])
    if params.get("category"):
        stmt = stmt.where(AuditLog.category == params["category"])
    if params.get("actor_type"):
        stmt = stmt.where(AuditLog.actor_type == params["actor_type"])
    if params.get("q"):
        q = f"%{params['q']}%"
        stmt = stmt.where(or_(AuditLog.action.ilike(q), AuditLog.model.ilike(q), AuditLog.actor_label.ilike(q),
                              AuditLog.message.ilike(q)))  # fmt: skip
    if params.get("since"):
        try:
            stmt = stmt.where(AuditLog.ts >= datetime.fromisoformat(params["since"]).replace(tzinfo=UTC))
        except ValueError:
            pass
    return stmt.order_by(AuditLog.ts.desc())


@router.get("/audit")
async def audit(
    request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    params = {k: v for k, v in request.query_params.items() if v}
    page = max(1, int(params.pop("page", 1) or 1))
    rows = (
        (await session.execute(_audit_query(params).offset((page - 1) * PAGE).limit(PAGE + 1)))
        .scalars()
        .all()
    )
    connections = (await session.execute(select(Connection).order_by(Connection.name))).scalars().all()
    return await render(request, "audit.html", user, session, rows=rows[:PAGE], has_next=len(rows) > PAGE, page=page,
                        params=params, connections=connections)  # fmt: skip


def _csv_safe(value):
    value = "" if value is None else str(value)
    return "'" + value if value[:1] in ("=", "+", "-", "@") else value


@router.get("/audit/export.csv")
async def audit_export(request: Request, user: User = Depends(require_role("operator")),
                       session: AsyncSession = Depends(get_session)):  # fmt: skip
    params = {k: v for k, v in request.query_params.items() if v}
    rows = (await session.execute(_audit_query(params).limit(50000))).scalars().all()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["fecha", "actor_tipo", "actor", "instancia", "base_datos", "accion", "categoria", "modelo",
                "registros", "estado", "mensaje", "duracion_ms", "ip"])  # fmt: skip
    for r in rows:
        w.writerow([_csv_safe(v) for v in [r.ts.isoformat(), r.actor_type, r.actor_label, r.connection_label or "", r.database or "", r.action,
                    r.category, r.model or "", ",".join(map(str, r.record_ids or [])), r.status,
                    (r.message or "").replace("\n", " ")[:500], r.duration_ms or "", r.ip or ""]])  # fmt: skip
    await record(panel_actor(request, user), "audit_export", "admin", "ok", session=session, params=params)
    data = "﻿" + buf.getvalue()
    return StreamingResponse(iter([data]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=auditoria.csv"})  # fmt: skip


@router.get("/audit/{entry_id}")
async def audit_detail(entry_id: int, request: Request, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)):  # fmt: skip
    entry = await session.get(AuditLog, entry_id)
    if entry is None:
        raise HTTPException(404)
    return await render(request, "audit_detail.html", user, session, e=entry)
