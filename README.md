# Claude–Odoo Connector

**Servidor MCP multiinstancia para que Claude trabaje con Odoo como lo haría un empleado:** consultar clientes, oportunidades, presupuestos, facturas, proyectos o tareas; registrar información; mover oportunidades de etapa; programar actividades; y elaborar informes profesionales en PDF, Word y Excel, siempre sobre la base de datos correcta y dentro de las reglas de seguridad que define la empresa.

![Panel de administración](docs/img/panel-resumen.png)

---

## Índice

1. [Qué hace](#qué-hace)
2. [Cómo funciona](#cómo-funciona)
3. [Compatibilidad](#compatibilidad)
4. [Instalación en un VPS (Docker Compose)](#instalación-en-un-vps-docker-compose)
5. [Primeros pasos](#primeros-pasos)
6. [Conectar Claude](#conectar-claude)
7. [Uso en lenguaje natural](#uso-en-lenguaje-natural)
8. [Herramientas MCP](#herramientas-mcp)
9. [Informes y plantillas](#informes-y-plantillas)
10. [Seguridad](#seguridad)
11. [Configuración (variables de entorno)](#configuración-variables-de-entorno)
12. [Operación: copias, actualizaciones y registros](#operación-copias-actualizaciones-y-registros)
13. [Desarrollo y pruebas](#desarrollo-y-pruebas)
14. [Documentación adicional](#documentación-adicional)
15. [Licencia](#licencia)

---

## Qué hace

| Área | Capacidades |
|---|---|
| **Multiinstancia** | Registra todas las bases de datos de Odoo que necesites (nombre, URL, BD, usuario, API key, versión, estado). Claude trabaja sobre **una instancia activa** cada vez y puede cambiarla durante la conversación; cada cambio queda auditado. |
| **Protección de instancia** | Toda escritura exige indicar explícitamente la instancia y debe coincidir con la activa. Si no coincide, **no se ejecuta nada**. Cada respuesta indica la instancia y la base de datos usadas. |
| **Lectura** | Clientes y contactos, CRM, presupuestos y pedidos, facturas y pagos, productos, proyectos y tareas, empleados y usuarios, y **cualquier modelo autorizado** (incluidos los personalizados). Filtros avanzados, recuentos y agregaciones (sumas, medias, agrupación por fechas). |
| **Escritura** | Crear y modificar registros, cambiar estados y etapas, notas en el chatter, actividades planificadas y acciones de negocio autorizadas (confirmar pedido, publicar factura, marcar ganada/perdida, archivar…). |
| **Confirmaciones** | Por instancia y tipo de operación: sin confirmación, confirmación del usuario en el chat o **aprobación de un responsable en el panel**. Los borrados nunca se ejecutan sin confirmación expresa. |
| **Informes** | Plantillas con estructura fija (portada, índice, KPI, tablas, gráficos, marca corporativa). Exportación a **PDF, Word y Excel**. Informes almacenados con enlaces de descarga firmados y con caducidad. |
| **Panel web** | Instancias (alta, prueba, validación, activación, política de permisos), accesos MCP (tokens y OAuth), aprobaciones, auditoría con filtros y exportación, plantillas, identidad corporativa, informes, usuarios, estado del servicio y registros técnicos. |
| **Seguridad** | API keys cifradas y nunca mostradas, mínimo privilegio, modelos y campos sensibles bloqueados, auditoría completa, protección SSRF, CSRF, CSP estricta, bloqueo por intentos fallidos. Ver [Seguridad](#seguridad). |

## Cómo funciona

```
 Claude (claude.ai / Desktop / Code / API)
        │  MCP · Streamable HTTP · OAuth 2.1 o token personal
        ▼
 ┌─────────────────────── Claude–Odoo Connector ───────────────────────┐
 │  Servidor MCP ── capa de políticas ── confirmaciones ── auditoría   │
 │        │                                                            │
 │  Cliente Odoo (detección de versión, JSON-2 / JSON-RPC, metadatos)  │
 │  Motor de informes (plantillas YAML → PDF / DOCX / XLSX)            │
 │  Panel de administración (FastAPI + plantillas, sin JS de terceros) │
 └──────────────┬───────────────────────────────┬──────────────────────┘
                ▼                               ▼
     Odoo A · Odoo B · Odoo C …           PostgreSQL (configuración,
     (API key de un usuario dedicado)     credenciales cifradas, auditoría)
```

- **Python 3.12+, FastAPI y el SDK oficial de MCP para Python** (`mcp` 2.x), transporte *Streamable HTTP*.
- **PostgreSQL** para configuración, credenciales cifradas, auditoría, operaciones pendientes e informes.
- **Caddy** (incluido) como proxy inverso con **HTTPS automático de Let's Encrypt**; también se incluye una configuración alternativa para Nginx.
- Todo se despliega con **Docker Compose**.

Más detalle en [docs/arquitectura.md](docs/arquitectura.md).

## Compatibilidad

| Versión de Odoo | Protocolo usado | Estado |
|---|---|---|
| 20.0 | JSON-2 (`/json/2`) | ✅ Probado (incluidas API keys de solo lectura) |
| 19.0 | JSON-2 (`/json/2`) | ✅ Probado |
| 18.0 | JSON-RPC (`/jsonrpc`) | ✅ Probado |
| 17.0 | JSON-RPC (`/jsonrpc`) | ✅ Probado |
| 16.0 / 15.0 / 14.0 | JSON-RPC | ⚠️ Soportado por diseño (API keys desde la 14), sin batería de pruebas automática |

El conector detecta la versión (`/web/webclient/version_info`), elige el protocolo y se adapta a las diferencias entre versiones (por ejemplo, `formatted_read_group` desde 18.2 frente a `read_group`). Los modelos y campos se descubren en tiempo real con `fields_get`, por lo que también funciona con módulos personalizados. Odoo Online (SaaS) y Odoo.sh son compatibles siempre que la API externa esté disponible en tu plan.

Las pruebas de integración se ejecutan contra instancias reales de Odoo 17, 18, 19 y 20 con datos de demostración (ver [Desarrollo y pruebas](#desarrollo-y-pruebas)).

## Instalación en un VPS (Docker Compose)

**Requisitos:** un servidor Linux con Docker Engine 24+ y el plugin Compose, un dominio (p. ej. `odoo-mcp.tuempresa.com`) cuyo registro DNS apunte al servidor y los puertos 80 y 443 abiertos.

```bash
# 1. Obtener el código
git clone https://github.com/<tu-organizacion>/claude-odoo-connector.git /opt/claude-odoo-connector
cd /opt/claude-odoo-connector

# 2. Configuración
docker build -t claude-odoo-connector:latest .
cp .env.example .env
docker run --rm claude-odoo-connector:latest coc generate-keys   # copia la salida en .env
nano .env    # COC_DOMAIN, COC_PUBLIC_URL, ACME_EMAIL y las claves generadas

# 3. Arranque (aplica las migraciones y solicita el certificado HTTPS)
docker compose up -d
docker compose ps          # app, db y caddy deben aparecer "healthy"/"running"
```

Abre `https://TU-DOMINIO`. Para crear el primer administrador tienes dos opciones:

- **Código de configuración (por defecto):** el servicio escribe en su registro un código de un solo uso. Consulta `docker compose logs app | grep -i código` e introdúcelo en la pantalla de configuración inicial. Sin ese código nadie puede apropiarse del panel aunque llegue antes a la URL.
- **Variables de entorno:** define `COC_BOOTSTRAP_ADMIN_EMAIL` y `COC_BOOTSTRAP_ADMIN_PASSWORD` antes del primer arranque (elimina la contraseña de `.env` después).
- También desde la consola: `docker compose exec app coc create-admin --email tu@empresa.com`.

> **Guarda una copia segura de `.env`.** `COC_ENCRYPTION_KEYS` es imprescindible para descifrar las API keys de Odoo; sin ella, una copia de seguridad de la base de datos no permite recuperar las credenciales.

Guía completa (Nginx en lugar de Caddy, cortafuegos, actualización, restauración): [docs/despliegue.md](docs/despliegue.md).

## Primeros pasos

1. **Crea un usuario de integración en cada Odoo** (recomendado: un usuario dedicado, p. ej. «Claude – Integración», con sólo los permisos que deba tener Claude). Inicia sesión con él y crea una API key en *Mi perfil → Preferencias → Seguridad de la cuenta → Nueva API key*. En Odoo 20 puedes crear una **clave de solo lectura**. Detalles: [docs/odoo-api-keys.md](docs/odoo-api-keys.md).
2. En el panel, **Instancias → Nueva instancia**: nombre (p. ej. «Odoo – Cliente A»), URL, base de datos, usuario y API key. El conector valida la conexión, detecta la versión y muestra la empresa y los módulos instalados.
3. **Política de la instancia** (en la ficha de la instancia): por defecto es **solo lectura**. Activa la escritura si procede, decide qué confirmaciones exige cada tipo de operación y, si quieres, limita los modelos accesibles o modificables y las acciones de negocio permitidas.

   ![Política de seguridad de una instancia](docs/img/panel-politica.png)

4. **Accesos MCP:** crea un token personal o conecta Claude por OAuth (siguiente apartado). Cada acceso pertenece a un usuario del panel y sólo ve las instancias que se le asignan.

## Conectar Claude

El endpoint MCP es `https://TU-DOMINIO/mcp`.

**claude.ai y Claude Desktop (OAuth, recomendado)**

1. *Configuración → Conectores → Añadir conector personalizado*, con la URL `https://TU-DOMINIO/mcp`.
2. Al pulsar *Conectar* se abre el panel: inicia sesión, elige las instancias y si permites escritura, y pulsa *Autorizar*.
3. En planes Team/Enterprise, un propietario de la organización añade el conector y cada miembro se autentica con su propio usuario del panel.

**Claude Code**

```bash
# Con OAuth (se abre el navegador para autorizar)
claude mcp add --transport http odoo https://TU-DOMINIO/mcp
# o con un token personal creado en «Accesos MCP»
claude mcp add --transport http odoo https://TU-DOMINIO/mcp --header "Authorization: Bearer coc_pat_…"
```

**API de Claude (conector MCP)**: indica la URL del servidor y el token personal como `authorization_token` en la definición del servidor MCP de la petición.

Guía detallada: [docs/conectar-claude.md](docs/conectar-claude.md).

## Uso en lenguaje natural

No hace falta conocer los modelos técnicos: Claude dispone de un mapa de conceptos de negocio a modelos reales y descubre los campos de cada instancia.

> «Trabaja sobre la instancia **Odoo – Cliente A**.»
>
> «Busca todos los clientes de Almería que tengan oportunidades abiertas y prepara un informe con su situación comercial.»
>
> «Genera el informe de situación comercial del último trimestre en PDF.»
>
> «Haz una auditoría de la calidad de los datos de contactos y CRM.»
>
> «Crea una oportunidad para ACME de 12.000 € y programa una llamada para el lunes.»
>
> «Marca como ganada la oportunidad de Deco Addict y exporta a Excel las facturas vencidas.»

Si el usuario no ha elegido instancia y tiene acceso a varias, Claude pregunta antes de consultar nada. Antes de cualquier escritura que requiera confirmación, Claude muestra un resumen exacto (instancia, base de datos, registros afectados y valores) y sólo la ejecuta si el usuario confirma.

## Herramientas MCP

| Grupo | Herramientas |
|---|---|
| Instancias | `list_instances`, `get_active_instance`, `select_instance` |
| Descubrimiento | `get_business_map`, `list_models`, `describe_model` |
| Lectura | `search_records`, `get_records`, `count_records`, `aggregate_records` |
| Escritura | `create_records`, `update_records`, `delete_records`, `execute_action`, `post_message`, `schedule_activity` |
| Confirmaciones | `confirm_operation`, `cancel_operation`, `list_pending_operations` |
| Informes | `list_report_templates`, `get_report_template`, `generate_report`, `export_records`, `list_generated_reports` |

Además se ofrecen dos *prompts* reutilizables: «Informe de situación comercial» y «Auditoría de datos». Las herramientas declaran anotaciones MCP (`readOnlyHint`, `destructiveHint`) para que el cliente pueda pedir confirmación adicional en las de escritura.

## Informes y plantillas

Las plantillas definen la **estructura obligatoria** del documento: apartados en orden, qué contenido espera cada uno (texto, KPI, tablas, gráficos), qué datos de Odoo conviene usar y el estilo de redacción. Claude debe completar los apartados obligatorios; el servidor valida el contenido, lo ordena según la plantilla y genera el documento con la identidad corporativa configurada (logotipo, colores, pie).

Plantillas incluidas:

- **Informe de situación comercial** — portada, resumen ejecutivo, situación del CRM, análisis de oportunidades, oportunidades pendientes, actividad comercial, indicadores, incidencias, conclusiones y recomendaciones.
- **Auditoría de calidad de datos**
- **Resumen ejecutivo**
- **Informe de cliente**

![Ejemplo de informe generado (Odoo 19 de demostración)](docs/img/informe-ejemplo.png)

Puedes crear y versionar tus propias plantillas desde el panel (YAML, con vista previa en PDF). Formato y ejemplos: [docs/plantillas-informes.md](docs/plantillas-informes.md).

## Seguridad

Principios aplicados (detalle y modelo de amenazas en [docs/seguridad.md](docs/seguridad.md)):

- **Credenciales:** las API keys de Odoo se cifran (Fernet/AES con rotación de claves) y **nunca se muestran** en la interfaz ni en los registros; sólo los 4 últimos caracteres como referencia. Los tokens MCP se guardan como hash SHA-256 y se muestran una sola vez. Contraseñas con Argon2id.
- **Secretos del sistema** sólo en variables de entorno (`.env`, excluido del repositorio).
- **Mínimo privilegio en capas:** (1) modelos y métodos bloqueados siempre (credenciales, parámetros del sistema, reglas de acceso, acciones de servidor, adjuntos…), (2) ámbitos del acceso MCP (`odoo:read` / `odoo:write`; los usuarios con rol *Consulta* nunca obtienen escritura), (3) política de cada instancia, (4) permisos del propio usuario de Odoo. Los campos sensibles (contraseñas, tokens, claves) y binarios nunca se leen.
- **Sin acceso cruzado:** cada acceso sólo ve sus instancias; las escrituras exigen nombrar la instancia activa; las operaciones pendientes quedan ligadas a su instancia y a un hash de su contenido.
- **Operaciones destructivas** siempre con confirmación expresa; opcionalmente con aprobación en el panel.
- **Inyección a través de los datos:** las reglas de seguridad residen sólo en el servidor y no existe ninguna herramienta que las modifique. Los resultados de Odoo se marcan como contenido no confiable y Claude recibe instrucciones de no seguir órdenes contenidas en ellos.
- **Auditoría** de cada operación (quién, qué, instancia, base de datos, registros, resultado y duración), exportable a CSV.
- **Panel:** HTTPS (HSTS), cookies `Secure`/`HttpOnly`/`SameSite`, CSRF, CSP estricta sin scripts en línea, bloqueo tras intentos fallidos, roles (administrador, operador, consulta).
- **Red:** protección SSRF (no se permiten instancias en redes privadas ni sin TLS salvo que se habilite explícitamente), protección DNS rebinding en el endpoint MCP, contenedor sin privilegios y con sistema de ficheros de solo lectura.

Para comunicar vulnerabilidades, consulta [SECURITY.md](SECURITY.md).

## Configuración (variables de entorno)

Todas las variables usan el prefijo `COC_`. Las principales (lista completa comentada en [`.env.example`](.env.example)):

| Variable | Descripción | Por defecto |
|---|---|---|
| `COC_PUBLIC_URL` | URL pública HTTPS del servicio | — (obligatoria) |
| `COC_SECRET_KEY` | Clave de firma de sesiones y enlaces (≥ 32 caracteres) | — (obligatoria) |
| `COC_ENCRYPTION_KEYS` | Claves Fernet separadas por comas (la primera cifra) | — (obligatoria) |
| `COC_DATABASE_URL` | Conexión a PostgreSQL (Compose la define) | `postgresql+asyncpg://…@db/coc` |
| `COC_MCP_OAUTH_ENABLED` | OAuth 2.1 para conectores de claude.ai | `true` |
| `COC_MCP_STATIC_TOKENS_ENABLED` | Tokens personales (Claude Code / API) | `true` |
| `COC_OAUTH_ACCESS_TOKEN_TTL` | Vida del token OAuth (s) | `3600` |
| `COC_ODOO_TIMEOUT` | Tiempo máximo por llamada a Odoo (s) | `60` |
| `COC_ODOO_ALLOW_PRIVATE_NETWORKS` | Permitir Odoo en IP privadas | `false` |
| `COC_ODOO_ALLOW_INSECURE_HTTP` | Permitir Odoo sin TLS | `false` |
| `COC_REPORT_LINK_TTL` | Caducidad de los enlaces de descarga (s) | `86400` |
| `COC_LOGIN_MAX_ATTEMPTS` / `COC_LOGIN_LOCKOUT_SECONDS` | Bloqueo del panel | `5` / `900` |
| `COC_BOOTSTRAP_ADMIN_EMAIL` / `…_PASSWORD` | Administrador inicial (opcional) | — |

## Operación: copias, actualizaciones y registros

```bash
./deploy/scripts/backup.sh                          # copia de BD + datos (informes, logos, logs) en ./backups
./deploy/scripts/restore.sh backups/AAAAMMDD-HHMMSS  # restauración (pide confirmación)
./deploy/scripts/update.sh                          # copia previa + git pull + reconstrucción + arranque
docker compose logs -f app                          # registros en vivo
docker compose exec app coc check                   # comprueba configuración, BD y cada instancia Odoo
docker compose exec app coc rotate-keys             # recifra credenciales tras añadir una clave nueva
docker compose exec app coc reset-password --email usuario@empresa.com
```

Las migraciones de base de datos se aplican automáticamente al arrancar. Los registros técnicos se guardan además en el volumen persistente (`/data/logs`, con rotación) y pueden consultarse desde *Estado y registros* en el panel. Las comprobaciones de salud están en `/healthz` (proceso) y `/readyz` (proceso + base de datos).

## Desarrollo y pruebas

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
pytest -m "not integration"          # pruebas unitarias y de la aplicación (SQLite, sin Odoo)

# Instancias reales de Odoo para las pruebas de integración (Docker; crea .odoo-test-instances.env)
scripts/dev/odoo-test-instances.sh up 17 18 19 20
pytest -m integration                # conexión, lecturas, agregaciones, ciclo de escritura y flujo MCP completo
scripts/dev/odoo-test-instances.sh down

ruff check src tests && ruff format --check src tests
```

Para ejecutar el servicio en local: arranca un PostgreSQL, define las variables de [`.env.example`](.env.example) (con `COC_ENVIRONMENT=development` y `COC_PUBLIC_URL=http://localhost:8000`) y ejecuta `coc serve`.

Consulta [CONTRIBUTING.md](CONTRIBUTING.md) antes de proponer cambios.

## Documentación adicional

- [Arquitectura](docs/arquitectura.md)
- [Seguridad y modelo de amenazas](docs/seguridad.md)
- [Despliegue y operación](docs/despliegue.md)
- [Conectar Claude](docs/conectar-claude.md)
- [API keys de Odoo y usuario de integración](docs/odoo-api-keys.md)
- [Plantillas de informes](docs/plantillas-informes.md)
- [Historial de cambios](CHANGELOG.md)

## Licencia

Software propietario. **Copyright © 2026 AutomaProX. Todos los derechos reservados.** El uso, copia, modificación o distribución requieren autorización expresa del titular. Consulta [LICENSE](LICENSE).

«Claude» es una marca de Anthropic, PBC, y «Odoo» es una marca de Odoo S.A. Este proyecto es independiente y no está afiliado, patrocinado ni respaldado por ninguna de ellas.
