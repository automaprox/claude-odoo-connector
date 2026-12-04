#!/usr/bin/env bash
# Copia de seguridad completa. Programable con cron, p. ej.:
#   15 3 * * * cd /opt/claude-odoo-connector && ./deploy/scripts/backup.sh >> backups/backup.log 2>&1
# IMPORTANTE: guarda también una copia del fichero .env (COC_ENCRYPTION_KEYS) en un lugar seguro y
# separado: sin esas claves no se pueden descifrar las API keys de Odoo de la copia.
set -euo pipefail
cd "$(dirname "$0")/../.."
mkdir -p backups
docker compose --profile backup run --rm backup
