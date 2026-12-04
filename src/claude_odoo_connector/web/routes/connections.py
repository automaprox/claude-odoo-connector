"""Gestión de conexiones (instancias Odoo) y de sus políticas de acceso."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from ...audit.service import record
from ...connections.service import ConnectionService
from ...db.models import ActiveInstance, AuditLog, Connection, McpToken, OAuthGrant, User
from ...db.session import get_session
from ...odoo.netguard import UnsafeUrlError
from ...security.policy import ConfirmationMode, ConnectionPolicy
from ...state import get_state
from ..deps import current_user, flash, panel_actor, redirect, render, require_role, verify_csrf

router = APIRouter(prefix="/connections")

VERSIONS = ["auto", "16.0", "17.0", "18.0", "19.0", "20.0"]


def _svc(session: AsyncSession) -> ConnectionService:
    return ConnectionService(session, get_state().registry)


async def _get(session: AsyncSession, cid: int) -> Connection:
    conn = await session.get(Connection, cid)
    if conn is None:
        raise HTTPException(404, "Conexión no encontrada")
    return conn


def _lines(value: str | None) -> list[str]:
    return [x.strip() for x in (value or "").replace(",", "\n").splitlines() if x.strip()]


@router.get("")
async def list_connections(request: Request, user: User = Depends(current_user),
                           session: AsyncSession = Depends(get_session)):  # fmt: skip
    conns = await _svc(session).list()
    principals = [
        f"token:{t.id}"
        for t in (
            await session.execute(
                select(McpToken).where(McpToken.user_id == user.id, McpToken.revoked_at.is_(None))
            )
        ).scalars()
    ]
    principals += [f"grant:{g.id}" for g in (await session.execute(
        select(OAuthGrant).where(OAuthGrant.user_id == user.id, OAuthGrant.revoked_at.is_(None)))).scalars()]  # fmt: skip
    active_ids = set()
    if principals:
        rows = await session.execute(
            select(ActiveInstance.connection_id).where(
                ActiveInstance.principal_key.in_(principals), ActiveInstance.session_key == ""
            )
        )
        active_ids = {r[0] for r in rows}
    policies = {c.id: ConnectionPolicy.from_db(c.policy) for c in conns}
    return await render(request, "connections/list.html", user, session, connections=conns, policies=policies,
                        active_ids=active_ids, has_principals=bool(principals))  # fmt: skip


@router.get("/new")
async def new_form(request: Request, user: User = Depends(require_role("operator")),
                   session: AsyncSession = Depends(get_session)):  # fmt: skip
    return await render(
        request, "connections/form.html", user, session, conn=None, versions=VERSIONS, form={}
    )


@router.post("/new")
async def create(request: Request, user: User = Depends(require_role("operator")),
                 session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    data = {k: str(form.get(k) or "").strip() for k in ("name", "url", "database", "username", "declared_version",
                                                         "transport", "notes")}  # fmt: skip
    api_key = str(form.get("api_key") or "").strip()
    errors = [
        f"El campo «{k}» es obligatorio." for k in ("name", "url", "database", "username") if not data[k]
    ]
    if not api_key:
        errors.append("La API key es obligatoria.")
    svc = _svc(session)
    if (
        await session.execute(select(Connection).where(Connection.name == data["name"]))
    ).scalar_one_or_none():
        errors.append("Ya existe una conexión con ese nombre.")
    if not errors:
        try:
            conn = await svc.create(
                name=data["name"], url=data["url"], database=data["database"], username=data["username"],
                api_key=api_key, declared_version=data["declared_version"] or "auto",
                transport=data["transport"] or "auto", verify_tls=form.get("verify_tls") == "on", notes=data["notes"],
            )  # fmt: skip
        except (UnsafeUrlError, ValueError) as exc:
            errors.append(str(exc))
    if errors:
        return await render(request, "connections/form.html", user, session, conn=None, versions=VERSIONS,
                            form=data | {"verify_tls": form.get("verify_tls") == "on"}, errors=errors,
                            status_code=400)  # fmt: skip
    await record(panel_actor(request, user), "connection_create", "admin", "ok", connection=conn, session=session,
                 params={k: v for k, v in data.items() if k != "notes"})  # fmt: skip
    ok, message, _ = await svc.test(conn)
    await record(panel_actor(request, user), "connection_test", "admin", "ok" if ok else "error", connection=conn,
                 message=message, session=session)  # fmt: skip
    flash(request, f"Conexión creada. {message}", "ok" if ok else "error")
    return redirect(f"/connections/{conn.id}")


@router.get("/{cid}")
async def edit_form(cid: int, request: Request, user: User = Depends(current_user),
                    session: AsyncSession = Depends(get_session)):  # fmt: skip
    conn = await _get(session, cid)
    errors_log = (await session.execute(
        select(AuditLog).where(AuditLog.connection_id == cid, AuditLog.status.in_(["error", "denied"]))
        .order_by(AuditLog.ts.desc()).limit(15))).scalars().all()  # fmt: skip
    return await render(request, "connections/form.html", user, session, conn=conn, versions=VERSIONS,
                        policy=ConnectionPolicy.from_db(conn.policy), modes=list(ConfirmationMode),
                        errors_log=errors_log, form={})  # fmt: skip


@router.post("/{cid}")
async def update(cid: int, request: Request, user: User = Depends(require_role("operator")),
                 session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    conn = await _get(session, cid)
    fields = {k: str(form.get(k) or "").strip() or None for k in ("name", "url", "database", "username",
                                                                   "declared_version", "transport")}  # fmt: skip
    fields["notes"] = str(form.get("notes") or "")
    fields["verify_tls"] = form.get("verify_tls") == "on"
    fields["is_enabled"] = form.get("is_enabled") == "on"
    api_key = str(form.get("api_key") or "").strip() or None
    try:
        await _svc(session).update(conn, api_key=api_key, **fields)
    except (UnsafeUrlError, ValueError) as exc:
        flash(request, str(exc), "error")
        return redirect(f"/connections/{cid}")
    await record(panel_actor(request, user), "connection_update", "admin", "ok", connection=conn, session=session,
                 params={k: v for k, v in fields.items() if k != "notes"} | {"api_key_changed": bool(api_key)})  # fmt: skip
    flash(request, "Conexión actualizada." + (" API key sustituida." if api_key else ""))
    return redirect(f"/connections/{cid}")


@router.post("/{cid}/test")
async def test(cid: int, request: Request, user: User = Depends(require_role("operator")),
               session: AsyncSession = Depends(get_session)):  # fmt: skip
    await verify_csrf(request)
    conn = await _get(session, cid)
    ok, message, _ = await _svc(session).test(conn)
    await record(panel_actor(request, user), "connection_test", "admin", "ok" if ok else "error", connection=conn,
                 message=message, session=session)  # fmt: skip
    flash(request, message, "ok" if ok else "error")
    return redirect(request.headers.get("referer") or f"/connections/{cid}")


@router.post("/{cid}/policy")
async def update_policy(cid: int, request: Request, user: User = Depends(require_role("admin")),
                        session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    conn = await _get(session, cid)
    try:
        policy = ConnectionPolicy(
            allow_write=form.get("allow_write") == "on",
            allow_delete=form.get("allow_delete") == "on",
            allowed_models=_lines(form.get("allowed_models")),
            blocked_models=_lines(form.get("blocked_models")),
            writable_models=_lines(form.get("writable_models")),
            allowed_methods=_lines(form.get("allowed_methods")),
            hidden_fields=_lines(form.get("hidden_fields")),
            confirm_create=form.get("confirm_create") or "chat",
            confirm_write=form.get("confirm_write") or "chat",
            confirm_unlink=form.get("confirm_unlink") or "panel",
            confirm_method=form.get("confirm_method") or "chat",
            confirm_message=form.get("confirm_message") or "none",
            confirm_activity=form.get("confirm_activity") or "none",
            max_read_limit=int(form.get("max_read_limit") or 500),
            max_write_records=int(form.get("max_write_records") or 50),
        )
    except (ValidationError, ValueError) as exc:
        flash(request, f"Política no válida: {exc}", "error")
        return redirect(f"/connections/{cid}#policy")
    before = conn.policy
    conn.policy = policy.model_dump(mode="json")
    await record(panel_actor(request, user), "policy_update", "security", "ok", connection=conn, session=session,
                 params={"before": before, "after": conn.policy})  # fmt: skip
    flash(request, "Política de seguridad actualizada.")
    return redirect(f"/connections/{cid}#policy")


@router.post("/{cid}/activate")
async def activate(cid: int, request: Request, user: User = Depends(current_user),
                   session: AsyncSession = Depends(get_session)):  # fmt: skip
    """Selecciona esta instancia como activa para todos los accesos MCP del usuario."""
    await verify_csrf(request)
    conn = await _get(session, cid)
    tokens = (await session.execute(select(McpToken).where(McpToken.user_id == user.id,
                                                           McpToken.revoked_at.is_(None)))).scalars().all()  # fmt: skip
    grants = (await session.execute(select(OAuthGrant).where(OAuthGrant.user_id == user.id,
                                                             OAuthGrant.revoked_at.is_(None)))).scalars().all()  # fmt: skip
    keys = [(f"token:{t.id}", t.all_connections or cid in (t.connection_ids or [])) for t in tokens]
    keys += [(f"grant:{g.id}", g.all_connections or cid in (g.connection_ids or [])) for g in grants]
    applied = [k for k, allowed in keys if allowed]
    if not applied:
        flash(request, "Ninguno de tus accesos MCP tiene permiso sobre esta instancia.", "error")
        return redirect("/connections")
    # Sustituye la selección por defecto y las de sesiones abiertas: la próxima respuesta lo indicará a Claude.
    await session.execute(delete(ActiveInstance).where(ActiveInstance.principal_key.in_(applied)))
    for k in applied:
        session.add(ActiveInstance(principal_key=k, session_key="", connection_id=cid))
    await record(panel_actor(request, user), "select_instance", "admin", "ok", connection=conn, session=session,
                 params={"principals": applied})  # fmt: skip
    flash(request, f"«{conn.name}» es ahora la instancia activa para {len(applied)} acceso(s) MCP.")
    return redirect("/connections")


@router.post("/{cid}/delete")
async def delete_connection(cid: int, request: Request, user: User = Depends(require_role("admin")),
                            session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    conn = await _get(session, cid)
    if str(form.get("confirm_name") or "").strip() != conn.name:
        flash(request, "Para eliminar la conexión escribe exactamente su nombre.", "error")
        return redirect(f"/connections/{cid}")
    await record(
        panel_actor(request, user), "connection_delete", "admin", "ok", connection=conn, session=session
    )
    await _svc(session).delete(conn)
    flash(request, f"Conexión «{conn.name}» eliminada. Las credenciales cifradas se han borrado.")
    return redirect("/connections")
