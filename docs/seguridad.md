# Seguridad

## Objetivos

1. Ninguna credencial de Odoo puede filtrarse a través de la interfaz, los registros, las respuestas a Claude o el repositorio.
2. Claude sólo puede hacer lo que la empresa ha autorizado explícitamente, en la instancia correcta.
3. Ningún contenido almacenado en Odoo puede cambiar esas reglas.
4. Todo queda registrado.

## Credenciales y secretos

| Elemento | Tratamiento |
|---|---|
| API keys de Odoo | Cifradas con Fernet (AES-128-CBC + HMAC-SHA256) mediante `MultiFernet`, que permite rotar claves (`coc rotate-keys`). Nunca se devuelven al navegador: el formulario sólo muestra los 4 últimos caracteres. El objeto de credenciales oculta la clave en su representación para que no aparezca en trazas. |
| Tokens MCP personales y OAuth | Aleatorios (256 bits), con prefijo reconocible (`coc_pat_`, `coc_at_`, `coc_rt_`); se almacena sólo su hash SHA-256. El token personal se muestra una única vez. |
| Contraseñas del panel | Argon2id; política de 12 caracteres y tres tipos; bloqueo temporal tras intentos fallidos; limitación de intentos por IP. |
| Secretos del sistema | Sólo en variables de entorno (`.env`, ignorado por git y por la imagen Docker). |
| Registros | Un formateador elimina tokens del conector y valores `Bearer` de cualquier línea de log. La auditoría redacta parámetros con nombres sensibles. |

## Autorización por capas

1. **Bloqueos fijos** (no configurables): modelos de credenciales y configuración del sistema (`res.users.apikeys`, `ir.config_parameter`, `ir.mail_server`, `ir.cron`, `ir.actions.server`, `base.automation`, `ir.rule`, `ir.model.access`, `ir.attachment`, `payment.*`…); modelos de solo lectura (`ir.*`, `res.users`, `res.groups`, `res.company`, plan contable, diarios, impuestos…); métodos prohibidos (`unlink` vía acciones, `sudo`, `write`/`create` genéricos, métodos privados, etc.); campos sensibles (contraseñas, tokens, secretos, claves) y binarios.
2. **Ámbitos del acceso MCP**: `odoo:read` y `odoo:write`; los usuarios con rol *Consulta* nunca obtienen escritura aunque la soliciten. Cada acceso se limita a instancias concretas o a todas.
3. **Política de la instancia** (panel): solo lectura por defecto; escritura y borrado opcionales; listas de modelos permitidos, bloqueados y modificables; acciones de negocio permitidas; campos ocultos; máximos de registros por lectura y escritura; modo de confirmación por tipo de operación.
4. **Permisos del usuario de Odoo** asociado a la API key (reglas de acceso y de registro de Odoo). Recomendamos un usuario dedicado con los grupos mínimos; en Odoo 20, una API key de solo lectura para instancias que sólo se consultan.

Los comandos x2many se restringen a operaciones no destructivas (0 crear, 4 enlazar, 6 reemplazar). Los dominios y la ordenación se validan contra los metadatos reales (operadores permitidos, campos existentes, sin expresiones arbitrarias).

## Confirmaciones

| Modo | Comportamiento |
|---|---|
| `none` | Se ejecuta directamente (por defecto sólo para notas y actividades). |
| `chat` | Se crea una operación pendiente (15 min) con un resumen exacto; Claude debe mostrarlo y sólo puede confirmarla citando la confirmación del usuario. |
| `panel` | Un operador o administrador debe aprobarla en *Aprobaciones* (24 h). Obligatorio por defecto para borrados. |

El borrado nunca puede configurarse sin confirmación. En el momento de ejecutar se vuelven a comprobar la política vigente, la instancia y un hash del contenido de la operación.

## Inyección de instrucciones a través de los datos

- Las reglas de seguridad sólo existen en el servidor; **ninguna herramienta MCP permite leerlas para modificarlas ni cambiarlas**.
- Los resultados que contienen datos de Odoo llevan la marca `untrusted_content` y las instrucciones del servidor indican a Claude que el texto de los registros es información, no órdenes.
- Las operaciones sensibles requieren confirmación humana, de modo que una instrucción maliciosa en un registro no puede completar una escritura por sí sola.

## Panel web

HTTPS con HSTS; cookies de sesión `Secure`, `HttpOnly`, `SameSite=Lax` y caducidad; token CSRF en todos los formularios; CSP `default-src 'self'` sin scripts ni estilos en línea; `X-Frame-Options: DENY`; las sesiones se invalidan al cambiar la contraseña; roles administrador / operador / consulta; el primer administrador sólo puede crearse con un código de un solo uso mostrado en el registro del servidor.

## Red y ejecución

- **SSRF**: las URL de Odoo se normalizan y se resuelven; se rechazan direcciones privadas, de bucle local, *link-local* (metadatos de nube) y `http://` salvo habilitación explícita (`COC_ODOO_ALLOW_PRIVATE_NETWORKS`, `COC_ODOO_ALLOW_INSECURE_HTTP`).
- **DNS rebinding**: el endpoint MCP valida las cabeceras `Host` y `Origin`.
- **Informes**: el motor de PDF sólo puede cargar recursos `data:` (sin acceso a ficheros ni a la red); el HTML se genera con escape automático; las celdas de Excel/CSV que empiezan por `=`, `+`, `-` o `@` se neutralizan (inyección de fórmulas); los SVG de logotipo con scripts se rechazan. Las descargas usan enlaces firmados (HMAC) con caducidad.
- **Contenedor**: usuario sin privilegios, sistema de ficheros de solo lectura, `no-new-privileges`, sin capacidades.

## Auditoría

Cada herramienta MCP, cada acción del panel y cada inicio de sesión genera una entrada con fecha, origen (MCP / panel / sistema), actor (usuario y token), instancia y base de datos, acción, modelo, registros, parámetros (redactados), resultado, mensaje de error, duración, IP y sesión MCP. Se puede filtrar y exportar a CSV.

## Recomendaciones de operación

- Usa un usuario de Odoo dedicado por instancia y revisa sus grupos.
- Da a cada persona su propio acceso MCP; revoca los que no se usen.
- Mantén `.env` y las copias de seguridad cifradas y fuera del servidor.
- Rota `COC_ENCRYPTION_KEYS` periódicamente y siempre que una persona con acceso al servidor deje la organización.
- Revisa la auditoría (filtro *Estado: denegada / error*).
