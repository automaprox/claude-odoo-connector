# Plantillas de informes

Una plantilla fija la **estructura** del documento: qué apartados tiene, en qué orden, cuáles son obligatorios, qué tipo de contenido lleva cada uno y qué datos de Odoo conviene consultar. Claude rellena el contenido; el servidor lo valida contra la plantilla, lo ordena y genera el documento con la identidad corporativa. Así, todos los informes del mismo tipo tienen el mismo aspecto y la misma estructura, los prepare quien los prepare.

## Ciclo de uso

1. `list_report_templates` → Claude elige la plantilla (también por nombre aproximado: «el informe comercial»).
2. `get_report_template` → recibe los apartados, las indicaciones de cada uno y los datos sugeridos.
3. Consulta Odoo (`aggregate_records`, `search_records`…).
4. `generate_report` con un objeto por apartado. Si falta un apartado obligatorio o sobra uno desconocido, el servidor rechaza el informe y explica qué falta.
5. Se devuelven enlaces de descarga firmados (caducan según `COC_REPORT_LINK_TTL`). Los informes quedan en *Informes generados* del panel.

## Formato (YAML)

```yaml
slug: situacion-comercial            # identificador (minúsculas, números y guiones)
name: Informe de situación comercial
description: Estado del CRM y de la actividad comercial…
cover:
  enabled: true
  document_label: Informe de situación comercial
  confidentiality: Documento confidencial — uso interno
table_of_contents: true
number_sections: true
orientation: portrait                # o landscape
default_formats: [pdf]               # pdf, docx, xlsx
style_notes: >-
  Redacción profesional en español, tono ejecutivo y objetivo…
sections:
  - key: resumen_ejecutivo           # [a-z0-9_]
    title: Resumen ejecutivo
    required: true
    expects: [text, kpis]            # text, kpis, tables, charts
    guidance: >-
      5-8 líneas con las conclusiones clave y 4-6 KPI principales…
    suggested_data:
      - "crm.lead: aggregate_records por stage_id con expected_revenue:sum"
```

La portada (empresa, título, periodo, fecha, referencia) y el índice se generan automáticamente.

## Contenido que envía Claude por apartado

```json
{
  "key": "situacion_crm",
  "text": "Texto en **Markdown** (párrafos, listas, negritas).",
  "kpis":   [{"label": "Pipeline abierto", "value": "320.200 €", "hint": "17 oportunidades", "trend": "up"}],
  "tables": [{"title": "Pipeline por etapa", "columns": ["Etapa", "Nº", "Importe"], "rows": [["Nueva", 3, 104000]]}],
  "charts": [{"type": "bar", "title": "Importe por etapa", "labels": ["Nueva", "Cualificada"],
              "series": [{"name": "Importe", "values": [104000, 87300]}]}]
}
```

Tipos de gráfico: `bar`, `hbar`, `line`, `pie`, `stacked_bar`.

## Formatos de salida

| Formato | Contenido |
|---|---|
| PDF | Portada con la marca, índice con números de página, apartados numerados, tarjetas KPI, tablas con cabecera repetida, gráficos vectoriales, pie con empresa y paginación. |
| Word (DOCX) | Misma estructura y contenido, editable. |
| Excel (XLSX) | Una hoja de resumen (KPI) y una hoja por tabla, con cabeceras formateadas. |

`export_records` genera además exportaciones directas de registros de Odoo a Excel o CSV sin pasar los datos por la conversación (hasta `COC_MAX_REPORT_ROWS` filas).

## Gestión en el panel

- *Plantillas*: crear (desde cero o duplicando otra), editar el YAML con validación, vista previa en PDF con datos de ejemplo, activar/desactivar. Cada guardado incrementa la versión; los informes generados registran la versión usada.
- *Identidad corporativa*: nombre de empresa, logotipo (PNG, JPG o SVG sin scripts, máx. 2 MB), colores principal y de acento y texto del pie. Puede haber varias identidades (p. ej. una por cliente) y asignarse a plantillas concretas; la marcada como predeterminada se usa en el resto.
