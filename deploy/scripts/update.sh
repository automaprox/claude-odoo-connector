#!/usr/bin/env bash
# Actualización: copia de seguridad, descarga de la nueva versión, reconstrucción y arranque.
# Las migraciones de base de datos se aplican automáticamente al arrancar (coc serve).
set -euo pipefail
cd "$(dirname "$0")/../.."
echo "1/4 Copia de seguridad previa"; ./deploy/scripts/backup.sh
echo "2/4 Descargando cambios";       git pull --ff-only
echo "3/4 Reconstruyendo imagen";     docker compose build --pull app
echo "4/4 Reiniciando servicios";     docker compose up -d
docker compose ps
echo "Comprueba el estado con: docker compose logs -f app"
