"""Especificación de plantillas de informe y del contenido que aporta Claude."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


class SectionSpec(BaseModel):
    key: str = Field(pattern=r"^[a-z0-9_]{1,40}$")
    title: str = Field(min_length=1, max_length=150)
    required: bool = True
    guidance: str = Field("", description="Qué debe contener el apartado (instrucciones para Claude).")
    suggested_data: list[str] = Field(default_factory=list, description="Datos de Odoo recomendados.")
    expects: list[Literal["text", "kpis", "tables", "charts"]] = Field(default_factory=lambda: ["text"])


class CoverSpec(BaseModel):
    enabled: bool = True
    document_label: str = "Informe"
    confidentiality: str = "Documento confidencial — uso interno"


class TemplateSpec(BaseModel):
    slug: str
    name: str = Field(min_length=3, max_length=200)
    description: str = ""
    cover: CoverSpec = Field(default_factory=CoverSpec)
    table_of_contents: bool = True
    number_sections: bool = True
    orientation: Literal["portrait", "landscape"] = "portrait"
    default_formats: list[Literal["pdf", "docx", "xlsx"]] = Field(default_factory=lambda: ["pdf"])
    style_notes: str = Field(
        "Redacción profesional en español, tono ejecutivo, frases concisas, cifras con separador de miles.",
        description="Indicaciones de estilo de redacción para Claude.",
    )
    sections: list[SectionSpec] = Field(min_length=1, max_length=40)

    @field_validator("slug")
    @classmethod
    def _slug(cls, v: str) -> str:
        if not SLUG_RE.match(v):
            raise ValueError("El identificador sólo admite minúsculas, números y guiones (2-63 caracteres).")
        return v

    @model_validator(mode="after")
    def _unique_keys(self) -> TemplateSpec:
        keys = [s.key for s in self.sections]
        if len(keys) != len(set(keys)):
            raise ValueError("Las claves de los apartados deben ser únicas.")
        return self


# ---------------------------------------------------------------------------- contenido
class Kpi(BaseModel):
    label: str = Field(max_length=80)
    value: str | int | float
    hint: str | None = Field(None, max_length=160)
    trend: Literal["up", "down", "flat"] | None = None


class Table(BaseModel):
    title: str | None = Field(None, max_length=200)
    columns: list[str] = Field(min_length=1, max_length=20)
    rows: list[list[Any]] = Field(default_factory=list, max_length=3000)
    note: str | None = Field(None, max_length=500)

    @model_validator(mode="after")
    def _shape(self) -> Table:
        n = len(self.columns)
        fixed = []
        for row in self.rows:
            row = list(row)[:n]
            row += [""] * (n - len(row))
            fixed.append(["" if v is None else v for v in row])
        self.rows = fixed
        return self


class Series(BaseModel):
    name: str = Field("", max_length=80)
    values: list[float | int | None] = Field(max_length=200)


class Chart(BaseModel):
    type: Literal["bar", "hbar", "line", "pie", "stacked_bar"] = "bar"
    title: str = Field("", max_length=200)
    labels: list[str] = Field(min_length=1, max_length=200)
    series: list[Series] = Field(min_length=1, max_length=8)
    y_label: str | None = Field(None, max_length=60)

    @model_validator(mode="after")
    def _lengths(self) -> Chart:
        for s in self.series:
            if len(s.values) != len(self.labels):
                raise ValueError(
                    f"La serie '{s.name}' tiene {len(s.values)} valores y hay {len(self.labels)} etiquetas."
                )
        return self


class SectionContent(BaseModel):
    key: str
    text: str = Field("", max_length=60000)
    kpis: list[Kpi] = Field(default_factory=list, max_length=24)
    tables: list[Table] = Field(default_factory=list, max_length=12)
    charts: list[Chart] = Field(default_factory=list, max_length=8)

    @property
    def is_empty(self) -> bool:
        return not (self.text.strip() or self.kpis or self.tables or self.charts)


class ReportContentError(ValueError):
    pass


def validate_content(
    spec: TemplateSpec, sections: list[dict[str, Any]]
) -> list[tuple[SectionSpec, SectionContent]]:
    """Valida que el contenido respeta la estructura fija de la plantilla y lo ordena según ella."""
    parsed: dict[str, SectionContent] = {}
    errors: list[str] = []
    valid_keys = {s.key for s in spec.sections}
    for i, raw in enumerate(sections):
        try:
            content = SectionContent.model_validate(raw)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"Apartado #{i + 1}: {exc}")
            continue
        if content.key not in valid_keys:
            errors.append(f"El apartado '{content.key}' no existe en la plantilla '{spec.slug}'.")
        elif content.key in parsed:
            errors.append(f"El apartado '{content.key}' aparece repetido.")
        else:
            parsed[content.key] = content
    for s in spec.sections:
        if s.required and (s.key not in parsed or parsed[s.key].is_empty):
            errors.append(f"Falta el contenido del apartado obligatorio '{s.key}' ({s.title}).")
    if errors:
        raise ReportContentError(
            "El informe no cumple la plantilla: "
            + " ".join(errors)
            + f" Apartados válidos, en orden: {', '.join(s.key for s in spec.sections)}."
        )
    return [(s, parsed[s.key]) for s in spec.sections if s.key in parsed and not parsed[s.key].is_empty]
