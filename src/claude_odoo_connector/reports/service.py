"""Motor de informes: plantillas, generación, almacenamiento y enlaces de descarga firmados."""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import Settings
from ..db.models import Branding, Connection, GeneratedReport, ReportTemplate, new_uuid
from ..security.crypto import constant_time_equals, sign
from .render import (
    BrandingData,
    ReportDocument,
    render_docx,
    render_pdf,
    render_xlsx,
    rows_to_csv,
    rows_to_xlsx,
)
from .spec import ReportContentError, TemplateSpec, validate_content

BUILTIN_DIR = Path(__file__).parent / "builtin"
MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv; charset=utf-8",
}


class TemplateNotFound(ValueError):
    pass


def load_builtin_specs() -> list[TemplateSpec]:
    specs = []
    for path in sorted(BUILTIN_DIR.glob("*.yaml")):
        specs.append(TemplateSpec.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))))
    return specs


class ReportEngine:
    def __init__(self, settings: Settings):
        self.settings = settings

    # ------------------------------------------------------------------ plantillas
    async def seed_builtin(self, session: AsyncSession) -> int:
        """Crea las plantillas incluidas si no existen (nunca sobrescribe cambios del usuario)."""
        created = 0
        for spec in load_builtin_specs():
            exists = (
                await session.execute(select(ReportTemplate).where(ReportTemplate.slug == spec.slug))
            ).scalar_one_or_none()
            if exists is None:
                session.add(
                    ReportTemplate(
                        slug=spec.slug, name=spec.name, description=spec.description, is_builtin=True,
                        spec=spec.model_dump(mode="json"),
                    )
                )  # fmt: skip
                created += 1
        await session.flush()
        return created

    async def list_templates(
        self, session: AsyncSession, include_inactive: bool = False
    ) -> list[ReportTemplate]:
        stmt = select(ReportTemplate).order_by(ReportTemplate.name)
        if not include_inactive:
            stmt = stmt.where(ReportTemplate.is_active.is_(True))
        return list((await session.execute(stmt)).scalars())

    async def find_template(self, session: AsyncSession, ref: str) -> ReportTemplate:
        """Busca por identificador o por nombre aproximado (selección en lenguaje natural)."""
        templates = await self.list_templates(session)
        ref_l = (ref or "").strip().lower()
        for t in templates:
            if ref_l in (t.slug, t.name.lower()):
                return t
        by_name = {t.name.lower(): t for t in templates} | {t.slug: t for t in templates}
        match = difflib.get_close_matches(ref_l, list(by_name), n=1, cutoff=0.5)
        if match:
            return by_name[match[0]]
        contains = [
            t for t in templates if ref_l and (ref_l in t.name.lower() or ref_l in t.description.lower())
        ]
        if len(contains) == 1:
            return contains[0]
        options = ", ".join(f"{t.slug} ({t.name})" for t in templates)
        raise TemplateNotFound(f"No existe la plantilla '{ref}'. Disponibles: {options}")

    @staticmethod
    def spec_of(tpl: ReportTemplate) -> TemplateSpec:
        return TemplateSpec.model_validate({**tpl.spec, "slug": tpl.slug, "name": tpl.name})

    def describe_for_llm(self, tpl: ReportTemplate) -> dict[str, Any]:
        spec = self.spec_of(tpl)
        return {
            "template": tpl.slug,
            "name": tpl.name,
            "version": tpl.version,
            "description": tpl.description,
            "style_notes": spec.style_notes,
            "default_formats": spec.default_formats,
            "cover": "La portada (identificación de la empresa, título, periodo, fecha) se genera automáticamente.",
            "sections_in_order": [
                {
                    "key": s.key,
                    "title": s.title,
                    "required": s.required,
                    "content_types": s.expects,
                    "guidance": s.guidance,
                    "suggested_data": s.suggested_data,
                }
                for s in spec.sections
            ],
            "how_to": "Llama a generate_report con un objeto por apartado: {key, text (markdown), kpis, tables, charts}.",
        }

    # ------------------------------------------------------------------ branding
    async def resolve_branding(self, session: AsyncSession, tpl: ReportTemplate | None) -> BrandingData:
        brand: Branding | None = tpl.branding if tpl is not None else None
        if brand is None:
            brand = (
                (await session.execute(select(Branding).where(Branding.is_default.is_(True))))
                .scalars()
                .first()
            )
        if brand is None:
            return BrandingData()
        return BrandingData(
            company_name=brand.company_name, primary_color=brand.primary_color, accent_color=brand.accent_color,
            footer_text=brand.footer_text, logo=brand.logo, logo_mime=brand.logo_mime,
        )  # fmt: skip

    # ------------------------------------------------------------------ generación
    def _report_dir(self, report_id: str) -> Path:
        now = datetime.now(UTC)
        d = self.settings.reports_dir / f"{now:%Y}" / f"{now:%m}" / report_id
        d.mkdir(parents=True, exist_ok=True)
        return d

    def _save(self, directory: Path, stem: str, ext: str, data: bytes) -> dict[str, Any]:
        path = directory / f"{stem}.{ext}"
        path.write_bytes(data)
        return {
            "path": str(path.relative_to(self.settings.reports_dir)),
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "filename": path.name,
        }

    async def generate(
        self,
        session: AsyncSession,
        *,
        template_ref: str | ReportTemplate,
        title: str,
        subtitle: str | None,
        period: str | None,
        sections: list[dict[str, Any]],
        formats: list[str],
        connection: Connection | None,
        created_by: str,
        principal_key: str | None,
    ) -> GeneratedReport:
        # Una plantilla concreta (vista previa del panel, incluso inactiva) o una referencia de Claude (sólo activas).
        tpl = (
            template_ref
            if isinstance(template_ref, ReportTemplate)
            else await self.find_template(session, template_ref)
        )
        spec = self.spec_of(tpl)
        ordered = validate_content(spec, sections)
        formats = [f.lower() for f in formats] or list(spec.default_formats)
        bad = [f for f in formats if f not in ("pdf", "docx", "xlsx")]
        if bad:
            raise ReportContentError(f"Formatos no soportados: {bad}. Usa pdf, docx o xlsx.")
        report_id = new_uuid()
        doc = ReportDocument(
            spec=spec,
            template_version=tpl.version,
            title=title.strip(),
            subtitle=subtitle,
            period=period,
            sections=ordered,
            branding=await self.resolve_branding(session, tpl),
            prepared_for=(connection.company_name or connection.name) if connection else None,
            database=connection.database if connection else None,
            reference=f"{spec.slug.upper()[:12]}-{datetime.now(UTC):%Y%m%d}-{report_id[:6].upper()}",
        )
        renderers = {"pdf": render_pdf, "docx": render_docx, "xlsx": render_xlsx}
        directory = self._report_dir(report_id)
        stem = _safe_stem(title)
        files: dict[str, Any] = {}
        for fmt in dict.fromkeys(formats):
            data = await asyncio.to_thread(renderers[fmt], doc)
            files[fmt] = self._save(directory, stem, fmt, data)
        report = GeneratedReport(
            id=report_id, template_slug=tpl.slug, template_version=tpl.version, title=doc.title,
            connection_id=connection.id if connection else None,
            connection_label=connection.name if connection else None,
            created_by=created_by, principal_key=principal_key, files=files,
        )  # fmt: skip
        session.add(report)
        await session.flush()
        return report

    async def export_rows(
        self,
        session: AsyncSession,
        *,
        title: str,
        model: str,
        rows: list[dict[str, Any]],
        fields_meta: dict[str, Any],
        fmt: str,
        connection: Connection | None,
        created_by: str,
        principal_key: str | None,
    ) -> GeneratedReport:
        fmt = fmt.lower()
        if fmt not in ("xlsx", "csv"):
            raise ReportContentError("Formato de exportación no soportado: usa xlsx o csv.")
        names: list[str] = []
        for r in rows:
            for k in r:
                if k not in names:
                    names.append(k)
        columns = [(n, str((fields_meta.get(n) or {}).get("string") or n)) for n in names]
        branding = await self.resolve_branding(session, None)
        data = (
            await asyncio.to_thread(rows_to_xlsx, title, columns, rows, branding.primary_color)
            if fmt == "xlsx"
            else rows_to_csv(columns, rows)
        )
        report_id = new_uuid()
        files = {fmt: self._save(self._report_dir(report_id), _safe_stem(title), fmt, data)}
        report = GeneratedReport(
            id=report_id, template_slug=f"export:{model}"[:64], template_version=1, title=title,
            connection_id=connection.id if connection else None,
            connection_label=connection.name if connection else None,
            created_by=created_by, principal_key=principal_key, files=files,
        )  # fmt: skip
        session.add(report)
        await session.flush()
        return report

    # ------------------------------------------------------------------ descargas
    def file_path(self, report: GeneratedReport, fmt: str) -> Path | None:
        info = (report.files or {}).get(fmt)
        if not info:
            return None
        path = (self.settings.reports_dir / info["path"]).resolve()
        if not path.is_relative_to(self.settings.reports_dir.resolve()) or not path.exists():
            return None
        return path

    def _signature(self, report_id: str, fmt: str, expires: int) -> str:
        return sign(f"report:{report_id}:{fmt}:{expires}", self.settings.secret_key)

    def download_links(self, report: GeneratedReport) -> dict[str, str]:
        expires = int(time.time()) + self.settings.report_link_ttl
        links = {}
        for fmt in report.files or {}:
            q = urlencode({"exp": expires, "sig": self._signature(report.id, fmt, expires)})
            links[fmt] = f"{self.settings.public_url}/d/{report.id}/{fmt}?{q}"
        return links

    def verify_link(self, report_id: str, fmt: str, expires: int, sig: str) -> bool:
        if expires < time.time():
            return False
        return constant_time_equals(self._signature(report_id, fmt, expires), sig)


def _safe_stem(title: str) -> str:
    from ..connections.service import slugify

    return slugify(title)[:80] or "informe"
