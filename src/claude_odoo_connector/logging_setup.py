"""Configuración de logs: consola (docker logs) y fichero rotativo persistente."""

from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

_SECRET_RE = re.compile(r"(coc_(?:pat|at|rt)_[A-Za-z0-9_\-]{8})[A-Za-z0-9_\-]+|(bearer\s+)\S+", re.IGNORECASE)


class RedactingFormatter(logging.Formatter):
    """Evita que tokens o API keys aparezcan en los logs aunque algún mensaje los incluya por error."""

    def format(self, record: logging.LogRecord) -> str:
        msg = super().format(record)
        return _SECRET_RE.sub(lambda m: (m.group(1) or m.group(2)) + "[REDACTED]", msg)


def setup_logging(level: str, logs_dir: Path | None) -> None:
    fmt = RedactingFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(level.upper())
    for h in list(root.handlers):
        root.removeHandler(h)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    if logs_dir is not None:
        try:
            logs_dir.mkdir(parents=True, exist_ok=True)
            fh = logging.handlers.RotatingFileHandler(
                logs_dir / "app.log", maxBytes=10 * 1024 * 1024, backupCount=10, encoding="utf-8"
            )
            fh.setFormatter(fmt)
            root.addHandler(fh)
        except OSError:
            root.warning("No se puede escribir en %s; sólo se registrará en consola", logs_dir)
    for noisy in ("httpx", "httpcore", "fontTools", "weasyprint", "matplotlib"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
