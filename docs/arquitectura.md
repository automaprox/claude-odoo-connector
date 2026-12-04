# Arquitectura

## Componentes

| Componente | Módulo | Responsabilidad |
|---|---|---|
| Aplicación ASGI | `main.py` | Une el panel (FastAPI), el servidor MCP (SDK oficial, *Streamable HTTP*) y los endpoints OAuth en un único proceso. Cabeceras de seguridad, sesiones, ciclo de vida. |
| Servidor MCP | `mcp_server/` | Herramientas, *prompts* e instrucciones para Claude. Resolución del usuario (principal) a partir del token, instancia activa, auditoría y traducción de errores. |
| Autenticación MCP | `security/mcp_auth.py` | Proveedor OAuth 2.1 respaldado en base de datos (registro dinámico de clientes, PKCE, códigos de un solo uso, rotación de *refresh tokens*, revocación) y verificador de tokens personales. |
| Políticas | `security/policy.py` | Capas de autorización: bloqueos fijos, ámbitos del acceso, política de la instancia, límites. |
| Cliente Odoo | `odoo/` | Detección de versión, transportes JSON-2 y JSON-RPC, metadatos con caché, validación de dominios y campos, agregaciones normalizadas, mapa de conceptos de negocio, protección SSRF. |
| Operaciones | `operations/` | Ejecución de escrituras y gestión de operaciones pendientes de confirmación (TTL, hash de integridad). |
| Informes | `reports/` | Especificaciones de plantilla (YAML + Pydantic), validación del contenido, renderizado HTML→PDF (WeasyPrint), DOCX (python-docx), XLSX (openpyxl), gráficos (matplotlib), almacenamiento y enlaces firmados. |
| Panel | `web/` | Rutas, plantillas Jinja2, CSS y un JS mínimo (sin dependencias externas ni scripts en línea). |
| Persistencia | `db/`, `migrations/` | SQLAlchemy 2 asíncrono sobre PostgreSQL; migraciones Alembic aplicadas al arrancar. |
| CLI | `cli.py` | `coc serve`, `migrate`, `create-admin`, `reset-password`, `generate-keys`, `rotate-keys`, `seed`, `check`. |

## Flujo de una petición MCP

1. Claude envía la petición a `/mcp` con `Authorization: Bearer …`.
2. El SDK valida el token con el verificador del conector, que lo busca por hash en la base de datos, comprueba caducidad, revocación, recurso (RFC 8707) y que el usuario del panel siga activo.
3. La herramienta abre un `ToolContext`: recarga el principal (ámbitos e instancias permitidas **en cada llamada**, de modo que una revocación es inmediata) y determina la instancia activa para ese principal y esa sesión MCP.
4. Se aplican las políticas, se valida el modelo, el dominio y los campos contra los metadatos reales de la instancia y se ejecuta la llamada a Odoo con la API key de esa instancia.
5. En escrituras, según la política: ejecución directa, operación pendiente de confirmación en el chat, u operación pendiente de aprobación en el panel.
6. Todo se registra en la auditoría; la respuesta incluye siempre la instancia y la base de datos.

## Instancia activa

- Se guarda por **principal** (token o autorización OAuth) **y sesión MCP**, con un valor por defecto por principal que también se puede fijar desde el panel (*Instancias → Activar*).
- Si el principal sólo tiene acceso a una instancia, se selecciona automáticamente.
- Las herramientas de escritura reciben un parámetro `instance` obligatorio que debe coincidir con la instancia activa; si no coincide, la operación se rechaza sin ejecutar nada (protección frente a errores de contexto en conversaciones largas o tras cambiar de instancia).
- Una operación pendiente sólo puede confirmarse con la misma instancia activa con la que se preparó.

## Compatibilidad entre versiones de Odoo

| Aspecto | Odoo ≤ 18 | Odoo ≥ 19 |
|---|---|---|
| Protocolo | `/jsonrpc` (`execute_kw`) | `/json/2/<modelo>/<método>` con `Authorization: bearer` |
| `create` | `vals_list` posicional | `vals_list` con nombre |
| Agrupaciones | `read_group` (≤ 18.1) / `formatted_read_group` (≥ 18.2) | `formatted_read_group` |
| API keys | Sin caducidad hasta 17; con duración desde 18 | Con duración; ámbito `rpc` y claves de solo lectura (20) |

Los resultados se normalizan (por ejemplo, las agrupaciones por fecha devuelven siempre la etiqueta legible) para que Claude reciba el mismo formato en todas las versiones.

## Modelo de datos (resumen)

`users`, `brandings`, `connections` (API key cifrada + política JSON), `mcp_tokens`, `oauth_clients`, `oauth_grants`, `oauth_codes`, `oauth_tokens`, `oauth_pending_authorizations`, `active_instances`, `pending_operations`, `audit_logs`, `report_templates`, `generated_reports`, `system_settings`.

## Procesos y escalado

El servicio se ejecuta como un único proceso uvicorn asíncrono (suficiente para decenas de usuarios concurrentes: el trabajo es fundamentalmente de E/S hacia Odoo). Las sesiones MCP y el código de configuración inicial viven en memoria del proceso; para varias réplicas sería necesario afinidad de sesión en el proxy.
