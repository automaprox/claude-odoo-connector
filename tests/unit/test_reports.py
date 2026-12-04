import io

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from claude_odoo_connector.reports.render import (
    BrandingData,
    ReportDocument,
    build_html,
    render_docx,
    render_pdf,
    render_xlsx,
    rows_to_csv,
    rows_to_xlsx,
)
from claude_odoo_connector.reports.service import load_builtin_specs
from claude_odoo_connector.reports.spec import ReportContentError, validate_content


def _spec(slug):
    return next(s for s in load_builtin_specs() if s.slug == slug)


def test_builtin_templates_load():
    slugs = {s.slug for s in load_builtin_specs()}
    assert {"situacion-comercial", "auditoria-datos", "resumen-ejecutivo", "informe-cliente"} <= slugs
    # El informe de situación comercial respeta la estructura pedida (portada + 9 apartados).
    keys = [s.key for s in _spec("situacion-comercial").sections]
    assert keys[0] == "resumen_ejecutivo" and keys[-1] == "recomendaciones" and len(keys) == 9


def test_content_must_follow_template():
    spec = _spec("situacion-comercial")
    with pytest.raises(ReportContentError, match="obligatorio"):
        validate_content(spec, [{"key": "conclusiones", "text": "x"}])
    with pytest.raises(ReportContentError, match="no existe"):
        validate_content(spec, [{"key": "inventado", "text": "x"}])
    full = [{"key": s.key, "text": f"Texto {s.key}"} for s in reversed(spec.sections)]
    ordered = validate_content(spec, full)
    assert [s.key for s, _ in ordered] == [s.key for s in spec.sections]  # reordenado según la plantilla


def _doc():
    spec = _spec("situacion-comercial")
    sections = [{"key": s.key, "text": "Texto con **negrita** y acentos: áéíóú ñ €."} for s in spec.sections]
    sections[1]["kpis"] = [{"label": "Pipeline", "value": 125000.5}]
    sections[1]["tables"] = [
        {"columns": ["Cliente", "Importe"], "rows": [['=HYPERLINK("x")', 10], ["B", 20]]}
    ]
    sections[1]["charts"] = [
        {"type": "bar", "title": "G", "labels": ["A", "B"], "series": [{"name": "s", "values": [1, 2]}]}
    ]
    return ReportDocument(spec=spec, template_version=1, title="Informe <script>alert(1)</script>", subtitle=None,
                          period="T1 2026", sections=validate_content(spec, sections), branding=BrandingData(),
                          reference="REF-1")  # fmt: skip


def test_render_pdf_docx_xlsx():
    doc = _doc()
    pdf = render_pdf(doc)
    reader = PdfReader(io.BytesIO(pdf))
    text = "".join(p.extract_text() for p in reader.pages)
    assert len(reader.pages) >= 3 and "Resumen ejecutivo" in text
    assert reader.metadata.title.startswith("Informe")
    html = build_html(doc)
    assert "<script>alert" not in html and "&lt;script&gt;" in html  # contenido escapado, nunca ejecutable
    assert render_docx(doc)[:2] == b"PK"
    wb = load_workbook(io.BytesIO(render_xlsx(doc)))
    values = [
        c.value for ws in wb.worksheets for row in ws.iter_rows() for c in row if isinstance(c.value, str)
    ]
    assert not any(v.startswith("=") for v in values), "inyección de fórmulas no neutralizada"


def test_exports_neutralize_formulas():
    cols = [("name", "Nombre"), ("x", "X")]
    rows = [{"name": "=1+1", "x": "@SUM(A1)"}, {"name": "normal", "x": 3}]
    wb = load_workbook(io.BytesIO(rows_to_xlsx("T", cols, rows, "#1F3A5F")))
    vals = [c.value for row in wb.active.iter_rows() for c in row]
    assert "=1+1" not in vals and "@SUM(A1)" not in vals
    csv = rows_to_csv(cols, rows).decode("utf-8-sig")
    assert "\n=1+1" not in csv and ";@SUM" not in csv
