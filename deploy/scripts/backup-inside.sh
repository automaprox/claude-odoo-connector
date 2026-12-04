#!/bin/sh
# Ejecutado dentro del contenedor "backup": volcado de PostgreSQL + datos de la aplicación (informes, logos, logs).
set -eu
STAMP=$(date +%Y%m%d-%H%M%S)
DEST=/backups/$STAMP
mkdir -p "$DEST"
pg_dump -h db -U coc -d coc -Fc -f "$DEST/coc.dump"
tar -czf "$DEST/app-data.tar.gz" -C /data .
( cd "$DEST" && sha256sum coc.dump app-data.tar.gz > SHA256SUMS )
find /backups -mindepth 1 -maxdepth 1 -type d -mtime +"${BACKUP_RETENTION_DAYS:-14}" -exec rm -rf {} +
echo "Copia creada en backups/$STAMP"
