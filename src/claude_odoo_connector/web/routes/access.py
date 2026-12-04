"""Accesos MCP: tokens personales, autorizaciones OAuth y pantalla de consentimiento."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from mcp.server.auth.provider import construct_redirect_uri
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ...audit.service import record
from ...db.models import Connection, McpToken, OAuthClient, OAuthGrant, OAuthPendingAuthorization, User
from ...db.models import OAuthToken as OAuthTokenRow
from ...db.session import get_session
from ...security.crypto import generate_token, hash_token
from ...security.mcp_auth import PAT_PREFIX, create_grant_and_code
from ...security.policy import SCOPE_READ, SCOPE_WRITE
from ...security.principals import effective_scopes
from ..deps import ROLE_LEVEL, current_user, flash, panel_actor, redirect, render, verify_csrf

router = APIRouter()


def _parse_scopes(form, user: User) -> list[str]:
    scopes = [SCOPE_READ]
    if form.get("write") == "on":
        scopes.append(SCOPE_WRITE)
    return effective_scopes(scopes, user)


def _parse_connections(form) -> tuple[bool, list[int]]:
    all_conns = form.get("all_connections") == "on"
    ids = [int(x) for x in form.getlist("connection_ids") if str(x).isdigit()]
    return all_conns, ids


@router.get("/access")
async def access(
    request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    is_admin = ROLE_LEVEL[user.role] >= ROLE_LEVEL["admin"]
    tq = select(McpToken).order_by(McpToken.created_at.desc())
    gq = select(OAuthGrant).order_by(OAuthGrant.created_at.desc())
    if not is_admin:
        tq = tq.where(McpToken.user_id == user.id)
        gq = gq.where(OAuthGrant.user_id == user.id)
    conns = (await session.execute(select(Connection).order_by(Connection.name))).scalars().all()
    new_token = request.session.pop("new_token", None)
    return await render(request, "access.html", user, session, tokens=(await session.execute(tq)).scalars().all(),
                        grants=(await session.execute(gq)).scalars().all(), connections=conns,
                        conn_names={c.id: c.name for c in conns}, new_token=new_token, is_admin=is_admin)  # fmt: skip


@router.post("/access/tokens")
async def create_token(request: Request, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    name = str(form.get("name") or "").strip()[:120] or "Token MCP"
    all_conns, ids = _parse_connections(form)
    if not all_conns and not ids:
        flash(request, "Selecciona al menos una instancia o marca «todas».", "error")
        return redirect("/access")
    days = int(form.get("expires_days") or 0)
    token = generate_token(PAT_PREFIX)
    row = McpToken(
        name=name, user_id=user.id, token_hash=hash_token(token), token_prefix=token[:12],
        scopes=_parse_scopes(form, user), all_connections=all_conns, connection_ids=ids,
        expires_at=datetime.now(UTC) + timedelta(days=days) if days > 0 else None,
    )  # fmt: skip
    session.add(row)
    await session.flush()
    await record(panel_actor(request, user), "token_create", "security", "ok", session=session,
                 params={"token_id": row.id, "name": name, "scopes": row.scopes, "all": all_conns, "ids": ids})  # fmt: skip
    request.session["new_token"] = {"name": name, "value": token}
    return redirect("/access#nuevo-token")


async def _owned(session: AsyncSession, model, obj_id, user: User):
    obj = await session.get(model, obj_id)
    if obj is None or (obj.user_id != user.id and user.role != "admin"):
        raise HTTPException(404)
    return obj


@router.post("/access/tokens/{tid}/revoke")
async def revoke_token(tid: int, request: Request, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)):  # fmt: skip
    await verify_csrf(request)
    tok = await _owned(session, McpToken, tid, user)
    tok.revoked_at = datetime.now(UTC)
    await record(panel_actor(request, user), "token_revoke", "security", "ok", session=session,
                 params={"token_id": tid, "name": tok.name})  # fmt: skip
    flash(request, f"Token «{tok.name}» revocado. Deja de funcionar inmediatamente.")
    return redirect("/access")


@router.post("/access/grants/{gid}/revoke")
async def revoke_grant(gid: str, request: Request, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)):  # fmt: skip
    await verify_csrf(request)
    grant = await _owned(session, OAuthGrant, gid, user)
    now = datetime.now(UTC)
    grant.revoked_at = now
    await session.execute(update(OAuthTokenRow).where(OAuthTokenRow.grant_id == gid).values(revoked_at=now))
    await record(panel_actor(request, user), "oauth_revoke", "security", "ok", session=session,
                 params={"grant_id": gid, "client": grant.client_id})  # fmt: skip
    flash(request, "Autorización OAuth revocada.")
    return redirect("/access")


# ----------------------------------------------------------------------------- OAuth consent
async def _pending(session: AsyncSession, request_id: str) -> OAuthPendingAuthorization:
    pending = await session.get(OAuthPendingAuthorization, request_id)
    if pending is None or pending.expires_at.replace(tzinfo=UTC) < datetime.now(UTC):
        raise HTTPException(
            400, "La solicitud de autorización no existe o ha caducado. Vuelve a conectar desde Claude."
        )
    return pending


@router.get("/oauth/consent")
async def consent_form(request: Request, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)):  # fmt: skip
    pending = await _pending(session, request.query_params.get("request", ""))
    client = await session.get(OAuthClient, pending.client_id)
    info = client.client_info if client else {}
    redirect_host = urlsplit(pending.params.get("redirect_uri", "")).netloc
    conns = (await session.execute(select(Connection).where(Connection.is_enabled.is_(True))
                                   .order_by(Connection.name))).scalars().all()  # fmt: skip
    return await render(request, "consent.html", user, session, pending=pending, client_name=info.get("client_name")
                        or pending.client_id, redirect_host=redirect_host, connections=conns,
                        can_write=user.role != "viewer")  # fmt: skip


@router.post("/oauth/consent")
async def consent(
    request: Request, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    form = await verify_csrf(request)
    pending = await _pending(session, str(form.get("request") or ""))
    params = pending.params
    if form.get("decision") != "allow":
        await session.delete(pending)
        await record(panel_actor(request, user), "oauth_consent", "security", "denied", session=session,
                     params={"client": pending.client_id})  # fmt: skip
        url = construct_redirect_uri(params["redirect_uri"], error="access_denied", state=params.get("state"))
        return RedirectResponse(url, status_code=303)
    all_conns, ids = _parse_connections(form)
    if not all_conns and not ids:
        flash(request, "Selecciona al menos una instancia.", "error")
        return redirect(f"/oauth/consent?request={pending.id}")
    scopes = _parse_scopes(form, user)
    code = await create_grant_and_code(pending=pending, user_id=user.id, scopes=scopes, all_connections=all_conns,
                                       connection_ids=ids, session=session)  # fmt: skip
    await record(panel_actor(request, user), "oauth_consent", "security", "ok", session=session,
                 params={"client": pending.client_id, "scopes": scopes, "all": all_conns, "ids": ids})  # fmt: skip
    url = construct_redirect_uri(params["redirect_uri"], code=code, state=params.get("state"))
    return RedirectResponse(url, status_code=303)
