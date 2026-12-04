# Despliegue y operación

## 1. Requisitos

- Servidor Linux (2 vCPU y 2 GB de RAM son suficientes para un equipo pequeño) con Docker Engine 24+ y el plugin `docker compose`.
- Un dominio o subdominio con registro DNS A/AAAA apuntando al servidor.
- Puertos 80 y 443 accesibles desde Internet (Let's Encrypt y Claude necesitan llegar al servidor; los conectores de claude.ai se conectan desde la infraestructura de Anthropic, no desde el equipo del usuario).
- Acceso de salida desde el servidor a las URL de tus instancias de Odoo.

Cortafuegos recomendado (UFW):

```bash
sudo ufw allow OpenSSH && sudo ufw allow 80/tcp && sudo ufw allow 443/tcp && sudo ufw enable
```

## 2. Instalación

```bash
sudo git clone https://github.com/<tu-organizacion>/claude-odoo-connector.git /opt/claude-odoo-connector
cd /opt/claude-odoo-connector
docker build -t claude-odoo-connector:latest .
cp .env.example .env
docker run --rm claude-odoo-connector:latest coc generate-keys     # pega la salida en .env
nano .env
chmod 600 .env
docker compose up -d
```

Valores mínimos en `.env`: `COC_DOMAIN`, `COC_PUBLIC_URL` (`https://` + dominio), `ACME_EMAIL`, `COC_SECRET_KEY`, `COC_ENCRYPTION_KEYS` y `POSTGRES_PASSWORD`.

Comprobación:

```bash
docker compose ps                         # app (healthy), db (healthy), caddy (running)
curl -s https://TU-DOMINIO/readyz         # {"status":"ok","database":"ok",...}
docker compose logs app | grep -i código  # código de configuración inicial (si no usas COC_BOOTSTRAP_ADMIN_*)
```

## 3. Servicios y persistencia

| Servicio | Imagen | Datos persistentes |
|---|---|---|
| `app` | construida desde `Dockerfile` (Ubuntu 24.04 LTS, Python 3.12) | volumen `app-data` → `/data` (informes, registros técnicos) |
| `db` | `postgres:16-alpine` | volumen `db-data` |
| `caddy` | `caddy:2-alpine` | volúmenes `caddy-data` (certificados) y `caddy-config` |

`app` no publica puertos: sólo es accesible a través de Caddy. Los tres servicios tienen comprobaciones de salud y reinicio automático, y los registros de Docker rotan (5 × 10 MB).

## 4. Proxy alternativo: Nginx + Certbot

Si el servidor ya usa Nginx:

1. Crea `docker-compose.override.yml`:
   ```yaml
   services:
     app:
       ports: ["127.0.0.1:8000:8000"]
     caddy:
       profiles: ["disabled"]
   ```
2. Copia `deploy/nginx/claude-odoo-connector.conf` a `/etc/nginx/sites-available/`, ajusta el dominio, enlázalo en `sites-enabled` y obtén el certificado con `sudo certbot --nginx -d TU-DOMINIO`.
3. Es importante mantener `proxy_buffering off` (respuestas MCP en *streaming*) y la cabecera `X-Forwarded-Proto`.

## 5. Copias de seguridad

```bash
./deploy/scripts/backup.sh
```

Genera `backups/AAAAMMDD-HHMMSS/` con el volcado de PostgreSQL (`coc.dump`), los datos de la aplicación (`app-data.tar.gz`) y sus sumas SHA-256; elimina las copias con más de `BACKUP_RETENTION_DAYS` días. Programación diaria:

```bash
( crontab -l 2>/dev/null; echo '15 3 * * * cd /opt/claude-odoo-connector && ./deploy/scripts/backup.sh >> backups/backup.log 2>&1' ) | crontab -
```

Copia `backups/` y `.env` fuera del servidor (almacenamiento cifrado). **Sin `COC_ENCRYPTION_KEYS` no se pueden descifrar las API keys guardadas en la copia.**

Restauración:

```bash
./deploy/scripts/restore.sh backups/AAAAMMDD-HHMMSS
```

## 6. Actualización

```bash
./deploy/scripts/update.sh
```

Hace una copia de seguridad, `git pull --ff-only`, reconstruye la imagen y reinicia. Las migraciones de base de datos se aplican automáticamente al arrancar (`coc serve`). Para volver a la versión anterior: `git checkout <versión>`, `docker compose build app`, restaurar la copia previa y `docker compose up -d`.

## 7. Rotación de claves

```bash
docker run --rm claude-odoo-connector:latest coc generate-keys   # usa sólo la nueva COC_ENCRYPTION_KEYS
# .env → COC_ENCRYPTION_KEYS=<nueva>,<antigua>
docker compose up -d app
docker compose exec app coc rotate-keys
# .env → COC_ENCRYPTION_KEYS=<nueva>
docker compose up -d app
```

Cambiar `COC_SECRET_KEY` cierra todas las sesiones del panel e invalida los enlaces de descarga emitidos.

## 8. Supervisión y registros

- `docker compose logs -f app` — registros en vivo (sin secretos).
- Panel → *Estado y registros* — configuración efectiva y últimas líneas del registro técnico, filtrables por nivel.
- `/healthz` (proceso) y `/readyz` (proceso + base de datos) para monitorización externa.
- `docker compose exec app coc check` — valida configuración, base de datos y conexión con cada instancia de Odoo (código de salida ≠ 0 si algo falla).

## 9. Solución de problemas

| Síntoma | Causa probable |
|---|---|
| Caddy no obtiene el certificado | El DNS no apunta al servidor o los puertos 80/443 están cerrados. Revisa `docker compose logs caddy`. |
| «Configuración incompleta» al arrancar | Faltan `COC_SECRET_KEY`, `COC_ENCRYPTION_KEYS` o `COC_PUBLIC_URL` no es HTTPS en producción. |
| «resuelve a una dirección interna» al registrar Odoo | Protección SSRF. Si tu Odoo está en una red privada, activa `COC_ODOO_ALLOW_PRIVATE_NETWORKS=true`. |
| «Invalid apikey» / autenticación fallida | API key caducada o revocada, usuario distinto del que creó la clave o base de datos incorrecta. |
| Claude no ve herramientas | El conector no está activado en la conversación, o el acceso MCP fue revocado o caducó (revisa *Accesos MCP*). |
| `421 Misdirected Request` o `Invalid Host header` en `/mcp` | El dominio no coincide con `COC_PUBLIC_URL`; añade hosts adicionales en `COC_MCP_ALLOWED_HOSTS`. |
