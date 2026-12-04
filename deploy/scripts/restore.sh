#!/usr/bin/env bash
# Restaura una copia: ./deploy/scripts/restore.sh backups/20260101-031500
# Requiere el mismo COC_ENCRYPTION_KEYS en .env que cuando se hizo la copia.
set -euo pipefail
cd "$(dirname "$0")/../.."
SRC="${1:?Indica la carpeta de la copia (backups/AAAAMMDD-HHMMSS)}"
[ -f "$SRC/coc.dump" ] || { echo "No existe $SRC/coc.dump"; exit 1; }
( cd "$SRC" && sha256sum -c SHA256SUMS )
read -r -p "Se sustituirán la base de datos y los datos actuales. Escribe RESTAURAR para continuar: " ok
[ "$ok" = "RESTAURAR" ] || { echo "Cancelado."; exit 1; }
docker compose stop app
docker compose exec -T db pg_restore -U coc -d coc --clean --if-exists --no-owner < "$SRC/coc.dump"
docker compose run --rm --no-deps -v "$(realpath "$SRC")":/restore:ro --entrypoint sh app \
  -c 'find /data -mindepth 1 -delete; tar -xzf /restore/app-data.tar.gz -C /data'
docker compose up -d app
echo "Restauración completada."
