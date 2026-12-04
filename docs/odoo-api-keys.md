# API keys de Odoo y usuario de integración

El conector actúa en Odoo con la identidad del usuario dueño de la API key: **todo lo que ese usuario no pueda hacer en Odoo, tampoco lo podrá hacer Claude**. Es la última capa de seguridad, así que conviene configurarla bien.

## Usuario de integración recomendado

1. En Odoo: *Ajustes → Usuarios → Nuevo*, p. ej. «Claude – Integración» con un correo propio.
2. Asigna sólo los grupos necesarios, por ejemplo:
   - CRM: *Usuario: solo sus documentos* o *Todos los documentos*.
   - Ventas: *Usuario* (evita *Administrador*).
   - Contabilidad/Facturación: *Facturación* o sólo lectura si no debe emitir facturas.
   - Proyecto: *Usuario*.
   - Empleados: sin acceso, salvo que sea imprescindible.
3. Limita las compañías permitidas si trabajas en multiempresa.
4. Si la integración sólo debe consultar, crea en Odoo 20 una **API key de solo lectura** o deja la instancia en modo *solo lectura* en el conector (o ambas cosas).

## Crear la API key

Inicia sesión **con el usuario de integración** y abre *Mi perfil / Preferencias → Seguridad de la cuenta*. Si no ves la sección de API keys, activa el modo desarrollador (*Ajustes → Activar el modo desarrollador*).

| Versión | Botón | Opciones |
|---|---|---|
| 14 – 17 | *Nueva API key* | Descripción. Sin caducidad. |
| 18 | *Nueva API key* | Descripción y duración (los usuarios que no son administradores tienen una duración máxima definida en sus grupos). |
| 19 | *Nueva API key* | Descripción y duración, con fecha personalizada (los usuarios que no son administradores tienen una duración máxima definida en sus grupos). |
| 20 | *Crear API key* / *Crear API key de solo lectura* | Descripción, ámbito (RPC) y duración (1 día, 1 mes, 1 año; «nunca» sólo para administradores). |

Copia la clave en el momento: Odoo no la vuelve a mostrar. Pégala en el formulario de la instancia del conector, que la cifra inmediatamente y comprueba la conexión.

## Caducidad y renovación

Desde Odoo 18 las claves pueden caducar (y las de usuarios no administradores siempre tienen una duración máxima). Cuando una clave caduque, Claude recibirá un error de autenticación y la prueba de conexión del panel (o `coc check`) lo mostrará; anota la fecha de caducidad al crearla. Genera una nueva clave y sustitúyela en *Instancias → (instancia) → API key*; el resto de la configuración se conserva.

## Base de datos y URL

- **URL**: la dirección con la que accedes a Odoo (`https://empresa.odoo.com`). Si pegas la del navegador (`…/odoo/crm`, `…/web#…`) el conector la recorta automáticamente.
- **Base de datos**: el nombre exacto (en Odoo Online suele coincidir con el subdominio). Se muestra en *Ajustes → Activar modo desarrollador* o en el selector de bases de datos.
- **Usuario**: el *login* del usuario dueño de la clave (normalmente su correo). El conector avisa si no coincide con el de la clave.
