# Conectar Claude

Endpoint MCP: `https://TU-DOMINIO/mcp` (transporte *Streamable HTTP*). El servidor admite dos formas de autenticación, que pueden convivir:

| Método | Para | Cómo se concede el acceso |
|---|---|---|
| **OAuth 2.1** (registro dinámico de clientes + PKCE) | claude.ai, Claude Desktop, aplicaciones móviles, Claude Code | El usuario inicia sesión en el panel y elige instancias y permisos en la pantalla de autorización. |
| **Token personal** (`coc_pat_…`) | Claude Code, API de Claude, automatizaciones | Se crea en *Accesos MCP*, con instancias, permisos y caducidad. |

## claude.ai / Claude Desktop

1. *Configuración → Conectores → Añadir conector personalizado*.
2. Nombre: `Odoo`. URL: `https://TU-DOMINIO/mcp`.
3. *Conectar* → se abre el panel del conector → inicia sesión → selecciona las instancias → marca *Escritura* si procede → *Autorizar*.
4. En una conversación, activa el conector desde el menú de herramientas.

Los planes Team y Enterprise requieren que un propietario de la organización añada el conector personalizado; después, cada miembro se autentica con su propio usuario del panel y obtiene sólo los permisos que le correspondan. El servidor debe ser accesible públicamente por HTTPS.

## Claude Code

```bash
# OAuth: abre el navegador para autorizar (también con /mcp dentro de Claude Code)
claude mcp add --transport http odoo https://TU-DOMINIO/mcp

# Token personal
claude mcp add --transport http odoo https://TU-DOMINIO/mcp \
  --header "Authorization: Bearer coc_pat_XXXXXXXX"
```

Añade `--scope project` o `--scope user` según quieras compartir la configuración con el proyecto o sólo con tu usuario. No guardes el token en ficheros versionados.

## API de Claude (conector MCP de la API de mensajes)

Incluye el servidor en la petición indicando su URL y un token personal (sigue la documentación vigente de Anthropic para el nombre exacto de los campos y la cabecera beta):

```json
"mcp_servers": [
  { "type": "url", "url": "https://TU-DOMINIO/mcp", "name": "odoo", "authorization_token": "coc_pat_XXXXXXXX" }
]
```

## Primer uso

> «¿Sobre qué instancias de Odoo puedo trabajar?»
> «Trabaja sobre Odoo – Cliente A.»

Claude muestra la instancia y la base de datos activas y las recuerda en cada respuesta. Si cambias de instancia, el cambio queda en la auditoría.

## Revocar el acceso

*Accesos MCP → Revocar* (token o autorización OAuth). El efecto es inmediato: cada llamada vuelve a validar el acceso contra la base de datos. Desactivar un usuario del panel invalida también todos sus accesos.
