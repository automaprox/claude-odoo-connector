"""Renderizado de informes: HTML → PDF (WeasyPrint), Word (python-docx) y Excel (openpyxl)."""

from __future__ import annotations

import base64
import io
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markdown_it import MarkdownIt
from markupsafe import Markup

from .charts import render_chart
from .spec import SectionContent, SectionSpec, TemplateSpec

ASSETS = Path(__file__).parent / "assets"
_md = MarkdownIt("commonmark", {"html": False, "linkify": False, "typographer": True}).enable("table")
_jinja = Environment(loader=FileSystemLoader(str(ASSETS)), autoescape=select_autoescape(["html", "j2"]))


def _css_str(value: str) -> Markup:
    """Escapa texto para una cadena CSS entre comillas dentro de <style> (sin romper el bloque)."""
    out = []
    for ch in str(value):
        if ch in ('"', "\\") or ord(ch) < 32 or ch in "<>&":
            out.append(f"\\{ord(ch):x} ")
        else:
            out.append(ch)
    return Markup("".join(out))  # noqa: S704 - todos los caracteres peligrosos se han escapado arriba


_jinja.filters["css_str"] = _css_str
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre",
          "noviembre", "diciembre"]  # fmt: skip
_NUMERIC_RE = re.compile(r"^-?[\d.,]+\s?(€|%|\$|EUR|USD|k|M)?$")


@dataclass
class BrandingData:
    company_name: str = "Claude–Odoo Connector"
    primary_color: str = "#1F3A5F"
    accent_color: str = "#E07A1F"
    footer_text: str = ""
    logo: bytes | None = None
    logo_mime: str | None = None


@dataclass
class ReportDocument:
    spec: TemplateSpec
    template_version: int
    title: str
    subtitle: str | None
    period: str | None
    sections: list[tuple[SectionSpec, SectionContent]]
    branding: BrandingData
    prepared_for: str | None = None
    database: str | None = None
    reference: str = ""
    issued: date = field(default_factory=date.today)


def fmt_number(v: Any) -> str:
    if isinstance(v, bool):
        return "Sí" if v else "No"
    if isinstance(v, int):
        return f"{v:,}".replace(",", ".")
    if isinstance(v, float):
        if v.is_integer() and abs(v) < 1e15:
            return f"{int(v):,}".replace(",", ".")
        return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return str(v)


def fmt_cell(v: Any) -> dict[str, str]:
    if isinstance(v, list) and len(v) == 2 and isinstance(v[0], int):  # many2one [id, nombre]
        return {"text": str(v[1]), "cls": ""}
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return {"text": fmt_number(v), "cls": "num"}
    text = "" if v is None or v is False else str(v)
    return {"text": text, "cls": "num" if _NUMERIC_RE.match(text.strip() or "x") else ""}


def long_date(d: date) -> str:
    return f"{d.day} de {MONTHS[d.month - 1]} de {d.year}"


def _data_uri(data: bytes, mime: str) -> str:
    return f"data:{mime};base64,{base64.b64encode(data).decode()}"


def _safe_fetcher():
    """Fetcher que sólo admite URIs ``data:``: WeasyPrint nunca descarga recursos externos
    (evita SSRF o fugas de información a partir del contenido del informe)."""
    from weasyprint.urls import URLFetcher

    return URLFetcher(allowed_protocols={"data"}, allow_redirects=False, timeout=5)


_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def safe_color(value: str | None, default: str) -> str:
    return value if value and _HEX_RE.match(value) else default


def build_html(doc: ReportDocument) -> str:
    b = doc.branding
    b.primary_color = safe_color(b.primary_color, "#1F3A5F")
    b.accent_color = safe_color(b.accent_color, "#E07A1F")
    sections_ctx = []
    for i, (sspec, content) in enumerate(doc.sections, start=1):
        charts = []
        for c in content.charts:
            svg = render_chart(c, primary=b.primary_color, accent=b.accent_color, fmt="svg")
            charts.append({"title": c.title, "uri": _data_uri(svg, "image/svg+xml")})
        tables = []
        for t in content.tables:
            tables.append({"title": t.title, "columns": t.columns, "note": t.note,
                           "rows_fmt": [[fmt_cell(v) for v in row] for row in t.rows]})  # fmt: skip
        kpis = [{**k.model_dump(), "value_fmt": fmt_number(k.value)} for k in content.kpis]
        sections_ctx.append(
            {
                "spec": sspec,
                "number": f"{i}." if doc.spec.number_sections else "",
                "html": _md.render(content.text) if content.text.strip() else "",
                "charts": charts,
                "content": {"kpis": kpis, "tables": tables},
            }
        )
    footer_left = " · ".join(x for x in [b.footer_text or b.company_name, doc.title] if x)
    return _jinja.get_template("report.html.j2").render(
        css=(ASSETS / "report.css").read_text(encoding="utf-8"),
        title=doc.title,
        subtitle=doc.subtitle,
        period=doc.period,
        spec=doc.spec,
        template_version=doc.template_version,
        branding=b,
        logo_uri=_data_uri(b.logo, b.logo_mime or "image/png") if b.logo else None,
        sections=sections_ctx,
        prepared_for=doc.prepared_for,
        database=doc.database,
        reference=doc.reference,
        issued_on=long_date(doc.issued),
        orientation=doc.spec.orientation,
        footer_left=footer_left[:150],
        header_right=(doc.prepared_for or "")[:80],
    )


def render_pdf(doc: ReportDocument) -> bytes:
    from weasyprint import HTML

    html = build_html(doc)
    # Título y autor del PDF se toman de <title> y <meta name="author"> de la plantilla HTML.
    return HTML(string=html, url_fetcher=_safe_fetcher(), base_url=str(ASSETS)).write_pdf()


# ============================================================================ Word
def _hex_to_rgb(color: str):
    from docx.shared import RGBColor

    color = color.lstrip("#")
    return RGBColor(int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16))


def _shade(cell, color: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color.lstrip("#"))
    tc_pr.append(shd)


def _add_inline(paragraph, children) -> None:
    bold = italic = False
    for tok in children or []:
        if tok.type == "strong_open":
            bold = True
        elif tok.type == "strong_close":
            bold = False
        elif tok.type == "em_open":
            italic = True
        elif tok.type == "em_close":
            italic = False
        elif tok.type in ("text", "code_inline"):
            run = paragraph.add_run(tok.content)
            run.bold, run.italic = bold, italic
        elif tok.type in ("softbreak", "hardbreak"):
            paragraph.add_run(" ")


def _markdown_to_docx(document, text: str, primary: str) -> None:
    tokens = _md.parse(text)
    list_stack: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok.type == "heading_open":
            inline = tokens[i + 1]
            level = min(int(tok.tag[1]) + 1, 4)
            h = document.add_heading(level=level)
            _add_inline(h, inline.children)
            i += 3
            continue
        if tok.type in ("bullet_list_open", "ordered_list_open"):
            list_stack.append("List Bullet" if tok.type == "bullet_list_open" else "List Number")
        elif tok.type in ("bullet_list_close", "ordered_list_close"):
            list_stack.pop()
        elif tok.type == "paragraph_open":
            inline = tokens[i + 1]
            style = list_stack[-1] if list_stack else None
            p = document.add_paragraph(style=style)
            _add_inline(p, inline.children)
            i += 3
            continue
        elif tok.type == "table_open":
            rows: list[list[str]] = []
            j = i + 1
            while tokens[j].type != "table_close":
                if tokens[j].type == "tr_open":
                    rows.append([])
                elif tokens[j].type == "inline":
                    rows[-1].append(tokens[j].content)
                j += 1
            if rows:
                _docx_table(document, rows[0], rows[1:], primary)
            i = j + 1
            continue
        i += 1


def _docx_table(document, columns: list[str], rows: list[list[Any]], primary: str) -> None:
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    table = document.add_table(rows=1, cols=len(columns))
    table.style = "Table Grid"
    for idx, col in enumerate(columns):
        cell = table.rows[0].cells[idx]
        cell.text = ""
        run = cell.paragraphs[0].add_run(str(col))
        run.bold = True
        run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
        run.font.size = Pt(8.5)
        _shade(cell, primary)
    for row in rows:
        cells = table.add_row().cells
        for idx, value in enumerate(row[: len(columns)]):
            f = fmt_cell(value) if not isinstance(value, str) else {"text": value, "cls": ""}
            cells[idx].text = ""
            run = cells[idx].paragraphs[0].add_run(f["text"])
            run.font.size = Pt(8.5)
            if f["cls"] == "num":
                cells[idx].paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.RIGHT
    document.add_paragraph()


def render_docx(doc: ReportDocument) -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
    from docx.shared import Cm, Pt, RGBColor

    b = doc.branding
    primary = _hex_to_rgb(b.primary_color)
    accent = _hex_to_rgb(b.accent_color)
    document = Document()
    for section in document.sections:
        section.top_margin = Cm(2.2)
        section.bottom_margin = Cm(2.0)
        section.left_margin = Cm(2.0)
        section.right_margin = Cm(2.0)
    styles = document.styles
    styles["Normal"].font.name = "Calibri"
    styles["Normal"].font.size = Pt(10)
    for lvl, size in ((1, 15), (2, 12), (3, 11), (4, 10)):
        st = styles[f"Heading {lvl}"]
        st.font.color.rgb = primary
        st.font.size = Pt(size)
        st.font.name = "Calibri"

    # Portada
    if doc.spec.cover.enabled:
        if b.logo:
            try:
                document.add_picture(io.BytesIO(b.logo), height=Cm(2.0))
            except Exception:  # noqa: BLE001, S110 - logo no compatible con Word (p. ej. SVG)
                pass
        else:
            p = document.add_paragraph()
            r = p.add_run(b.company_name)
            r.bold, r.font.size, r.font.color.rgb = True, Pt(14), primary
        for _ in range(6):
            document.add_paragraph()
        p = document.add_paragraph()
        r = p.add_run(doc.spec.cover.document_label.upper())
        r.font.size, r.font.color.rgb, r.bold = Pt(9), accent, True
        p = document.add_paragraph()
        r = p.add_run(doc.title)
        r.font.size, r.font.color.rgb, r.bold = Pt(26), primary, True
        if doc.subtitle:
            p = document.add_paragraph()
            r = p.add_run(doc.subtitle)
            r.font.size = Pt(13)
        for _ in range(4):
            document.add_paragraph()
        meta = [("Empresa analizada", doc.prepared_for), ("Periodo", doc.period),
                ("Fecha de emisión", long_date(doc.issued)), ("Elaborado por", b.company_name),
                ("Referencia", doc.reference)]  # fmt: skip
        for label, value in meta:
            if value:
                p = document.add_paragraph()
                r1 = p.add_run(f"{label}: ")
                r1.bold = True
                p.add_run(str(value))
        p = document.add_paragraph()
        r = p.add_run(doc.spec.cover.confidentiality)
        r.font.size, r.italic = Pt(8), True
        p.add_run().add_break(WD_BREAK.PAGE)

    # Pie de página
    footer = document.sections[0].footer.paragraphs[0]
    footer.text = f"{b.footer_text or b.company_name} · {doc.title}"
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for run in footer.runs:
        run.font.size = Pt(7.5)
        run.font.color.rgb = RGBColor(0x7A, 0x83, 0x94)

    for i, (sspec, content) in enumerate(doc.sections, start=1):
        number = f"{i}. " if doc.spec.number_sections else ""
        document.add_heading(f"{number}{sspec.title}", level=1)
        if content.kpis:
            _docx_table(document, ["Indicador", "Valor", "Comentario"],
                        [[k.label, fmt_number(k.value), k.hint or ""] for k in content.kpis], b.primary_color)  # fmt: skip
        if content.text.strip():
            _markdown_to_docx(document, content.text, b.primary_color)
        for c in content.charts:
            png = render_chart(c, primary=b.primary_color, accent=b.accent_color, fmt="png")
            if c.title:
                p = document.add_paragraph()
                r = p.add_run(c.title)
                r.bold = True
            document.add_picture(io.BytesIO(png), width=Cm(16))
        for t in content.tables:
            if t.title:
                p = document.add_paragraph()
                r = p.add_run(t.title)
                r.bold = True
            _docx_table(document, t.columns, t.rows, b.primary_color)
            if t.note:
                p = document.add_paragraph(t.note)
                p.runs[0].font.size = Pt(8)

    document.core_properties.title = doc.title
    document.core_properties.author = b.company_name
    buf = io.BytesIO()
    document.save(buf)
    return buf.getvalue()


# ============================================================================ Excel
def _xlsx_header(ws, row: int, columns: list[str], primary: str) -> None:
    from openpyxl.styles import Alignment, Font, PatternFill

    fill = PatternFill("solid", fgColor=primary.lstrip("#"))
    for idx, col in enumerate(columns, start=1):
        c = ws.cell(row=row, column=idx, value=_xlsx_value(str(col)))
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = fill
        c.alignment = Alignment(vertical="center", wrap_text=True)


def _xlsx_value(v: Any) -> Any:
    if isinstance(v, list) and len(v) == 2 and isinstance(v[0], int):
        return v[1]
    if isinstance(v, (list, dict)):
        return str(v)
    if v is False:
        return ""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") and not _NUMERIC_RE.match(v):
        return "'" + v  # neutraliza la inyección de fórmulas (los datos de Odoo no son de confianza)
    return v


def _autosize(ws) -> None:
    from openpyxl.utils import get_column_letter

    widths: dict[int, int] = {}
    for row in ws.iter_rows():
        for c in row:
            if c.value is not None:
                widths[c.column] = max(widths.get(c.column, 0), min(len(str(c.value)), 60))
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = max(10, w + 2)


def _safe_sheet_title(title: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]\*\?/\\:]", " ", title).strip()[:28] or "Datos"
    name, n = base, 2
    while name.lower() in used:
        name = f"{base[:25]} {n}"
        n += 1
    used.add(name.lower())
    return name


def render_xlsx(doc: ReportDocument) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    b = doc.branding
    wb = Workbook()
    ws = wb.active
    ws.title = "Resumen"
    used = {"resumen"}
    ws["A1"] = _xlsx_value(doc.title)
    ws["A1"].font = Font(bold=True, size=14, color=b.primary_color.lstrip("#"))
    ws["A2"] = _xlsx_value(" · ".join(x for x in [doc.prepared_for, doc.period, long_date(doc.issued)] if x))
    row = 4
    for i, (sspec, content) in enumerate(doc.sections, start=1):
        if content.kpis:
            ws.cell(row=row, column=1, value=f"{i}. {sspec.title}").font = Font(bold=True)
            row += 1
            _xlsx_header(ws, row, ["Indicador", "Valor", "Comentario"], b.primary_color)
            for k in content.kpis:
                row += 1
                ws.cell(row=row, column=1, value=_xlsx_value(k.label))
                ws.cell(row=row, column=2, value=_xlsx_value(k.value))
                ws.cell(row=row, column=3, value=_xlsx_value(k.hint or ""))
            row += 2
        for t in content.tables:
            sheet = wb.create_sheet(_safe_sheet_title(t.title or sspec.title, used))
            _xlsx_header(sheet, 1, t.columns, b.primary_color)
            for r in t.rows:
                sheet.append([_xlsx_value(v) for v in r])
            sheet.freeze_panes = "A2"
            sheet.auto_filter.ref = sheet.dimensions
            _autosize(sheet)
    _autosize(ws)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def rows_to_xlsx(
    title: str, columns: list[tuple[str, str]], rows: list[dict[str, Any]], primary: str
) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = _safe_sheet_title(title, set())
    _xlsx_header(ws, 1, [label for _, label in columns], primary)
    for r in rows:
        ws.append([_xlsx_value(r.get(name)) for name, _ in columns])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    _autosize(ws)
    info = wb.create_sheet("Información")
    info["A1"] = _xlsx_value(title)
    info["A1"].font = Font(bold=True, size=13)
    info["A2"] = f"Exportado el {long_date(date.today())} · {len(rows)} registros"
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def rows_to_csv(columns: list[tuple[str, str]], rows: list[dict[str, Any]]) -> bytes:
    import csv

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    writer.writerow([label for _, label in columns])
    for r in rows:
        writer.writerow([_xlsx_value(r.get(name)) for name, _ in columns])
    return ("﻿" + buf.getvalue()).encode("utf-8")
