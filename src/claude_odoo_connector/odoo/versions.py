"""Particularidades de cada versión de Odoo.

Esta capa concentra las diferencias conocidas y verificadas entre versiones, de modo que el
resto del código pida capacidades ("¿cómo agrego?") y no números de versión.

Verificado contra Odoo 17.0, 18.0, 19.0 y 20.0 (imágenes oficiales, ver tests de integración):

* Transporte: JSON-2 (``/json/2``) existe desde 19.0; ``/jsonrpc`` existe en todas y está marcado
  como obsoleto desde 19.0.
* Agregaciones: ``read_group`` es la API pública hasta 18.0; desde 18.2 (SaaS) / 19.0 la API
  pública es ``formatted_read_group(domain, groupby, aggregates, ...)``.
* ``sale.order.state``: el estado ``done`` desaparece en 17.0 (se sustituye por el booleano ``locked``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class OdooVersion:
    major: int
    minor: int = 0
    raw: str = ""
    saas: bool = False

    @property
    def label(self) -> str:
        return f"{'saas~' if self.saas else ''}{self.major}.{self.minor}"

    def at_least(self, major: int, minor: int = 0) -> bool:
        return (self.major, self.minor) >= (major, minor)

    # --- capacidades -------------------------------------------------------
    @property
    def has_json2(self) -> bool:
        return self.major >= 19

    @property
    def uses_formatted_read_group(self) -> bool:
        return self.at_least(18, 2)

    @property
    def sale_order_has_done_state(self) -> bool:
        return self.major <= 16


_VERSION_RE = re.compile(r"(saas~)?(\d+)\.(\d+)")


def parse_version(info: dict | str | None) -> OdooVersion | None:
    """Interpreta ``server_version_info`` / ``server_version`` devueltos por Odoo."""
    if info is None:
        return None
    if isinstance(info, dict):
        vi = info.get("server_version_info")
        raw = str(info.get("server_version") or info.get("server_serie") or "")
        if isinstance(vi, list) and vi:
            first = str(vi[0])
            saas = first.startswith("saas~")
            try:
                major = int(first.replace("saas~", ""))
                minor = int(vi[1]) if len(vi) > 1 and str(vi[1]).isdigit() else 0
                return OdooVersion(major, minor, raw or first, saas)
            except ValueError:
                pass
        info = raw
    m = _VERSION_RE.search(str(info))
    if not m:
        return None
    return OdooVersion(int(m.group(2)), int(m.group(3)), str(info), bool(m.group(1)))


SUPPORTED_MAJORS = (16, 17, 18, 19, 20)
