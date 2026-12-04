"""Estado compartido de la aplicación (servicios de larga vida)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .config import Settings
from .security.crypto import SecretBox

if TYPE_CHECKING:
    from .connections.service import ConnectionRegistry
    from .reports.service import ReportEngine


@dataclass
class AppState:
    settings: Settings
    box: SecretBox
    registry: ConnectionRegistry
    reports: ReportEngine
    # Código de un solo uso para /setup (sólo existe mientras no hay usuarios; se muestra en el log).
    setup_code: str | None = field(default=None, repr=False)


_state: AppState | None = None


def set_state(state: AppState | None) -> None:
    global _state
    _state = state


def get_state() -> AppState:
    if _state is None:
        raise RuntimeError("La aplicación no está inicializada")
    return _state
