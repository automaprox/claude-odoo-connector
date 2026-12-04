"""Plantillas de informe, identidad corporativa, informes generados y descargas."""

from __future__ import annotations

import re
import time

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import UploadFile  # request.form() devuelve el UploadFile de Starlette

from ...audit.service import Actor, record
from ...db.models import Branding, Connection, GeneratedReport, ReportTemplate, User
from ...db.session import get_session
from ...reports.render import safe_color
from ...reports.service import MIME
from ...reports.spec import TemplateSpec
from ...state import get_state
from ..deps import current_user, flash, panel_actor, redirect, render, require_role, verify_csrf

router = APIRouter()
MAX_LOGO = 2 * 1024 * 1024
# SVG: sin scripts, manejadores de eventos, objetos incrustados ni referencias externas.
_UNSAFE_SVG = re.compile(
    rb"<script|<foreignobject|<iframe|<embed|<object|\son[a-z]+\s*=|javascript:|(?:xlink:)?href\s*=\s*[\"']?(?!#|data:image/)",
    re.IGNORECASE,
)


def _detect_logo(data: bytes) -> str | None:
    """Tipo real del fichero por su contenido (no se confía en el tipo declarado por el navegador)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    head = data[:1024].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:4096].lower()):
        return "image/svg+xml"
    return None


def _spec_yaml(tpl: ReportTemplate) -> str:
    data = {k: v for k, v in tpl.spec.items() if k not in ("slug", "name")}
    return yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=110)


# ----------------------------------------------------------------------------- plantillas
@router.get("/templates")
async def templates_list(request: Request, user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)):  # fmt: skip
    items = await get_state().reports.list_templates(session, include_inactive=True)
    return await render(request, "templates/list.html", user, session, items=items)


@router.get("/templates/new")
async def template_new(request: Request, user: User = Depends(require_role("operator")),
                       session: AsyncSession = Depends(get_session), source: int | None = None):  # fmt: skip
    base = await session.get(ReportTemplate, source) if source else None
    spec_text = _spec_yaml(base) if base else yaml.safe_dump(
        {"description": "", "cover": {"enabled": True, "document_label": "Informe"},
         "sections": [{"key": "resumen", "title": "Resumen", "required": True, "guidance": "", "expects": ["text"]}]},
        allow_unicode=True, sort_keys=False)  # fmt: skip
    brandings = (await session.execute(select(Branding).order_by(Branding.name))).scalars().all()
    return await render(request, "templates/form.html", user, session, tpl=None, spec_text=spec_text,
                        name=f"{base.name} (copia)" if base else "", slug=f"{base.slug}-copia" if base else "",
                        brandings=brandings, branding_id=base.branding_id if base else None)  # fmt: skip


async def _save_template(request: Request, session: AsyncSession, user: User, tpl: ReportTemplate | None):
    form = await verify_csrf(request)
    name = str(form.get("name") or "").strip()
    slug = tpl.slug if tpl else str(form.get("slug") or "").strip().lower()
    spec_text = str(form.get("spec") or "")
    branding_id = int(form.get("branding_id")) if str(form.get("branding_id") or "").isdigit() else None
    errors: list[str] = []
    spec = None
    try:
        raw = yaml.safe_load(spec_text) or {}
        if not isinstance(raw, dict):
            raise ValueError("La especificación debe ser un objeto YAML.")
        spec = TemplateSpec.model_validate({**raw, "slug": slug, "name": name})
    except (yaml.YAMLError, ValidationError, ValueError) as exc:
        errors.append(f"Especificación no válida: {exc}")
    if tpl is None and spec is not None:
        exists = (
            await session.execute(select(ReportTemplate).where(ReportTemplate.slug == slug))
        ).scalar_one_or_none()
        if exists:
            errors.append("Ya existe una plantilla con ese identificador.")
    if errors:
        brandings = (await session.execute(select(Branding).order_by(Branding.name))).scalars().all()
        return await render(request, "templates/form.html", user, session, tpl=tpl, spec_text=spec_text, name=name,
                            slug=slug, errors=errors, brandings=brandings, branding_id=branding_id,
                            status_code=400)  # fmt: skip
    data = spec.model_dump(mode="json")
    if tpl is None:
        tpl = ReportTemplate(
            slug=slug, name=name, description=spec.description, spec=data, branding_id=branding_id
        )
        session.add(tpl)
        action = "template_create"
    else:
        tpl.name, tpl.description, tpl.spec, tpl.branding_id = name, spec.description, data, branding_id
        tpl.version += 1
        action = "template_update"
    tpl.is_active = form.get("is_active") == "on"  # casilla no marcada = no se envía
    await session.flush()
    await record(panel_actor(request, user), action, "report", "ok", session=session,
                 params={"template": slug, "version": tpl.version})  # fmt: skip
    flash(request, f"Plantilla guardada (versión {tpl.version}).")
    return redirect(f"/templates/{tpl.id}")


@router.post("/templates/new")
async def template_create(request: Request, user: User = Depends(require_role("operator")),
                          session: AsyncSession = Depends(get_session)):  # fmt: skip
    return await _save_template(request, session, user, None)


@router.get("/templates/{tid}")
async def template_edit(tid: int, request: Request, user: User = Depends(current_user),
                        session: AsyncSession = Depends(get_session)):  # fmt: skip
    tpl = await session.get(ReportTemplate, tid)
    if tpl is None:
        raise HTTPException(404)
    brandings = (await session.execute(select(Branding).order_by(Branding.name))).scalars().all()
    return await render(request, "templates/form.html", user, session, tpl=tpl, spec_text=_spec_yaml(tpl),
                        name=tpl.name, slug=tpl.slug, brandings=brandings, branding_id=tpl.branding_id)  # fmt: skip


@router.post("/templates/{tid}")
async def template_update(tid: int, request: Request, user: User = Depends(require_role("operator")),
                          session: AsyncSession = Depends(get_session)):  # fmt: skip
    tpl = await session.get(ReportTemplate, tid)
    if tpl is None:
        raise HTTPException(404)
    return await _save_template(request, session, user, tpl)


@router.post("/templates/{tid}/delete")
async def template_delete(tid: int, request: Request, user: User = Depends(require_role("admin")),
                          session: AsyncSession = Depends(get_session)):  # fmt: skip
    await verify_csrf(request)
    tpl = await session.get(ReportTemplate, tid)
    if tpl is None:
        raise HTTPException(404)
    await record(panel_actor(request, user), "template_delete", "report", "ok", session=session,
                 params={"template": tpl.slug})  # fmt: skip
    await session.delete(tpl)
    flash(request, "Plantilla eliminada. Los informes ya generados se conservan.")
    return redirect("/templates")


@router.post("/templates/{tid}/preview")
async def template_preview(tid: int, request: Request, user: User = Depends(require_role("operator")),
                           session: AsyncSession = Depends(get_session)):  # fmt: skip
    """Genera un PDF de ejemplo con contenido de muestra para revisar el diseño."""
    await verify_csrf(request)
    tpl = await session.get(ReportTemplate, tid)
    if tpl is None:
        raise HTTPException(404)
    engine = get_state().reports
    spec = engine.spec_of(tpl)
    sections = []
    for s in spec.sections:
        item = {"key": s.key, "text": f"*Texto de ejemplo.* {s.guidance or 'Contenido del apartado.'}"}
        if "kpis" in s.expects:
            item["kpis"] = [{"label": "Indicador A", "value": 125000, "hint": "Ejemplo", "trend": "up"},
                            {"label": "Indicador B", "value": "42 %", "trend": "flat"}]  # fmt: skip
        if "tables" in s.expects:
            item["tables"] = [{"title": "Tabla de ejemplo", "columns": ["Concepto", "Unidades", "Importe"],
                               "rows": [["Línea 1", 3, 1520.5], ["Línea 2", 12, 9800.0]]}]  # fmt: skip
        if "charts" in s.expects:
            item["charts"] = [{"type": "bar", "title": "Gráfico de ejemplo", "labels": ["Ene", "Feb", "Mar", "Abr"],
                               "series": [{"name": "Serie", "values": [12, 18, 9, 22]}]}]  # fmt: skip
        sections.append(item)
    report = await engine.generate(
        session, template_ref=tpl, title=f"Vista previa — {tpl.name}", subtitle="Contenido de ejemplo",
        period="Periodo de ejemplo", sections=sections, formats=["pdf"], connection=None,
        created_by=f"{user.email} (vista previa)", principal_key=None,
    )  # fmt: skip
    return redirect(f"/reports/{report.id}/download/pdf?inline=1")


# ----------------------------------------------------------------------------- identidad corporativa
@router.get("/branding")
async def branding_list(request: Request, user: User = Depends(current_user),
                        session: AsyncSession = Depends(get_session)):  # fmt: skip
    items = (await session.execute(select(Branding).order_by(Branding.name))).scalars().all()
    return await render(request, "branding.html", user, session, items=items)


@router.post("/branding")
async def branding_save(request: Request, user: User = Depends(require_role("admin")),
                        session: AsyncSession = Depends(get_session)):  # fmt: skip
    form = await verify_csrf(request)
    bid = form.get("id")
    item = await session.get(Branding, int(bid)) if str(bid or "").isdigit() else Branding()
    if item is None:
        raise HTTPException(404)
    item.name = str(form.get("name") or "").strip()[:120] or "Identidad"
    item.company_name = str(form.get("company_name") or "").strip()[:255] or item.name
    item.primary_color = safe_color(str(form.get("primary_color") or ""), "#1F3A5F")
    item.accent_color = safe_color(str(form.get("accent_color") or ""), "#E07A1F")
    item.footer_text = str(form.get("footer_text") or "").strip()[:500]
    logo = form.get("logo")
    if isinstance(logo, UploadFile) and logo.filename:
        data = await logo.read(MAX_LOGO + 1)
        mime = _detect_logo(data)
        if len(data) > MAX_LOGO or mime is None:
            flash(request, "El logotipo debe ser PNG, JPG o SVG de menos de 2 MB.", "error")
            return redirect("/branding")
        if mime == "image/svg+xml" and _UNSAFE_SVG.search(data):
            flash(request, "El SVG contiene scripts, eventos o referencias externas y no se admite.", "error")
            return redirect("/branding")
        item.logo, item.logo_mime = data, mime
    if form.get("remove_logo") == "on":
        item.logo, item.logo_mime = None, None
    if form.get("is_default") == "on":
        await session.execute(update(Branding).values(is_default=False))
        item.is_default = True
    else:
        item.is_default = False
    if item.id is None:
        session.add(item)
    await session.flush()
    await record(panel_actor(request, user), "branding_save", "report", "ok", session=session,
                 params={"branding": item.name})  # fmt: skip
    flash(request, "Identidad corporativa guardada.")
    return redirect("/branding")


@router.get("/branding/{bid}/logo")
async def branding_logo(
    bid: int, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
):
    from fastapi.responses import Response

    item = await session.get(Branding, bid)
    if item is None or not item.logo:
        raise HTTPException(404)
    headers = {
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox",
        "Cache-Control": "private",
    }
    return Response(item.logo, media_type=item.logo_mime or "image/png", headers=headers)


# ----------------------------------------------------------------------------- informes generados
@router.get("/reports")
async def reports_list(request: Request, user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session), connection: int | None = None):  # fmt: skip
    stmt = select(GeneratedReport).order_by(GeneratedReport.created_at.desc()).limit(200)
    if connection:
        stmt = stmt.where(GeneratedReport.connection_id == connection)
    items = (await session.execute(stmt)).scalars().all()
    connections = (await session.execute(select(Connection).order_by(Connection.name))).scalars().all()
    return await render(request, "reports.html", user, session, items=items, connections=connections,
                        selected=connection)  # fmt: skip


def _file_response(report: GeneratedReport, fmt: str, inline: bool = False) -> FileResponse:
    path = get_state().reports.file_path(report, fmt)
    if path is None:
        raise HTTPException(404, "Archivo no disponible")
    return FileResponse(
        path, media_type=MIME.get(fmt, "application/octet-stream"), filename=path.name,
        content_disposition_type="inline" if inline and fmt == "pdf" else "attachment",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )  # fmt: skip


@router.get("/reports/{rid}/download/{fmt}")
async def report_download(rid: str, fmt: str, request: Request, user: User = Depends(current_user),
                          session: AsyncSession = Depends(get_session), inline: int = 0):  # fmt: skip
    report = await session.get(GeneratedReport, rid)
    if report is None:
        raise HTTPException(404)
    await record(panel_actor(request, user), "report_download", "report", "ok", session=session,
                 params={"report_id": rid, "format": fmt})  # fmt: skip
    return _file_response(report, fmt, bool(inline))


@router.post("/reports/{rid}/delete")
async def report_delete(rid: str, request: Request, user: User = Depends(require_role("operator")),
                        session: AsyncSession = Depends(get_session)):  # fmt: skip
    await verify_csrf(request)
    report = await session.get(GeneratedReport, rid)
    if report is None:
        raise HTTPException(404)
    engine = get_state().reports
    for fmt in list(report.files or {}):
        path = engine.file_path(report, fmt)
        if path:
            path.unlink(missing_ok=True)
    await record(panel_actor(request, user), "report_delete", "report", "ok", session=session,
                 params={"report_id": rid, "title": report.title})  # fmt: skip
    await session.delete(report)
    flash(request, "Informe eliminado.")
    return redirect("/reports")


@router.get("/d/{rid}/{fmt}")
async def signed_download(rid: str, fmt: str, request: Request, exp: int = 0, sig: str = "",
                          session: AsyncSession = Depends(get_session)):  # fmt: skip
    """Descarga mediante enlace firmado y con caducidad (el enlace que Claude entrega al usuario)."""
    engine = get_state().reports
    if not engine.verify_link(rid, fmt, exp, sig):
        raise HTTPException(
            403, "Enlace no válido o caducado. Solicita uno nuevo o descárgalo desde el panel."
        )
    report = await session.get(GeneratedReport, rid)
    if report is None:
        raise HTTPException(404)
    ip = request.client.host if request.client else None
    await record(Actor("system", "enlace firmado", ip=ip), "report_download", "report", "ok", session=session,
                 params={"report_id": rid, "format": fmt, "expires": int(exp - time.time())})  # fmt: skip
    return _file_response(report, fmt)
