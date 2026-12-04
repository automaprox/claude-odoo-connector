# Claude–Odoo Connector — imagen de producción
FROM ubuntu:24.04 AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DEBIAN_FRONTEND=noninteractive \
    PATH=/opt/venv/bin:$PATH \
    MPLCONFIGDIR=/tmp/matplotlib \
    XDG_CACHE_HOME=/tmp/cache

# Python 3.12 (Ubuntu 24.04 LTS), bibliotecas de WeasyPrint (Pango/HarfBuzz) y tipografías para los informes.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-venv ca-certificates \
      libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz0b libharfbuzz-subset0 libfontconfig1 \
      fonts-inter fonts-dejavu-core curl tini \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 coc \
 && useradd --system --uid 10001 --gid coc --home-dir /app --shell /usr/sbin/nologin coc

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN python3 -m venv /opt/venv && pip install . && rm -rf /root/.cache

RUN mkdir -p /data/reports /data/logs && chown -R coc:coc /data
VOLUME ["/data"]
USER coc

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD curl -fsS http://127.0.0.1:8000/readyz || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
# `coc serve` aplica las migraciones pendientes y arranca uvicorn (un proceso: el estado de sesiones MCP es local).
CMD ["coc", "serve", "--host", "0.0.0.0", "--port", "8000"]
