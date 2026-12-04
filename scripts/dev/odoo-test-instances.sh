#!/usr/bin/env bash
# Levanta instancias Odoo de PRUEBA (con datos demo) para desarrollo y tests de integración.
# NO usar en producción.
#
# Uso:
#   scripts/dev/odoo-test-instances.sh up   [versiones...]   # por defecto: 17.0 18.0 19.0
#   scripts/dev/odoo-test-instances.sh down
#
# Cada versión X.0 queda en http://localhost:80XX, base de datos "odooXX",
# usuario "admin" / contraseña "admin". Se genera una API key para admin y se guarda en
# .odoo-test-instances.env (ignorado por git) para que los tests de integración la usen.
set -euo pipefail

NET=coc-odoo-test
PG=coc-odoo-test-pg
MODULES="${ODOO_TEST_MODULES:-crm,sale_management,account,project,hr,contacts}"
ENV_FILE="${ENV_FILE:-$(cd "$(dirname "$0")/../.." && pwd)/.odoo-test-instances.env}"

cmd="${1:-up}"; shift || true
versions=("$@"); [ ${#versions[@]} -eq 0 ] && versions=(17.0 18.0 19.0)

if [ "$cmd" = "down" ]; then
  docker ps -a --format '{{.Names}}' | grep '^coc-odoo-test' | xargs -r docker rm -f
  docker network rm "$NET" 2>/dev/null || true
  exit 0
fi

docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
if ! docker ps --format '{{.Names}}' | grep -q "^$PG$"; then
  docker rm -f "$PG" >/dev/null 2>&1 || true
  docker run -d --name "$PG" --network "$NET" \
    -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres postgres:16 >/dev/null
  until docker exec "$PG" pg_isready -U odoo >/dev/null 2>&1; do sleep 1; done
fi

touch "$ENV_FILE"

for v in "${versions[@]}"; do
  major="${v%%.*}"; name="coc-odoo-test-$major"; db="odoo$major"; port="80$major"
  echo ">> Odoo $v -> http://localhost:$port (db=$db)"
  docker rm -f "$name" >/dev/null 2>&1 || true
  # Hasta Odoo 18 los datos demo se cargan por defecto; desde 19 hay que pedirlos con --with-demo.
  demo_flag=""
  [ "$major" -ge 19 ] && demo_flag="--with-demo"
  docker exec "$PG" dropdb -U odoo --if-exists "$db"
  docker run --rm --network "$NET" --entrypoint odoo "odoo:$v" \
    --db_host="$PG" --db_user=odoo --db_password=odoo -d "$db" \
    -i "$MODULES" $demo_flag --stop-after-init --no-http --log-level=warn
  docker run -d --name "$name" --network "$NET" -p "$port:8069" --entrypoint odoo "odoo:$v" \
    --db_host="$PG" --db_user=odoo --db_password=odoo -d "$db" --db-filter="^$db\$" >/dev/null

  # API key (ámbito 'rpc': obligatorio desde Odoo 20; válido en versiones anteriores).
  # La firma de _generate cambió en Odoo 18.
  key=$(docker run --rm -i --network "$NET" --entrypoint odoo "odoo:$v" shell \
      --db_host="$PG" --db_user=odoo --db_password=odoo -d "$db" --no-http --log-level=error <<'PY' | tail -1
import inspect, datetime
admin = env.ref('base.user_admin')
gen = env['res.users.apikeys'].with_user(admin)._generate
params = inspect.signature(gen).parameters
if 'expiration_date' in params:
    k = gen('rpc', 'claude-odoo-connector-tests', datetime.datetime.now() + datetime.timedelta(days=60))
else:
    k = gen('rpc', 'claude-odoo-connector-tests')
env.cr.commit()
print(k)
PY
)
  sed -i "/^ODOO_TEST_${major}_/d" "$ENV_FILE"
  {
    echo "ODOO_TEST_${major}_URL=http://localhost:$port"
    echo "ODOO_TEST_${major}_DB=$db"
    echo "ODOO_TEST_${major}_USER=admin"
    echo "ODOO_TEST_${major}_APIKEY=$key"
  } >> "$ENV_FILE"
done
echo "Credenciales de prueba en $ENV_FILE"
