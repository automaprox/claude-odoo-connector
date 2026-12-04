# Guía de contribución

Gracias por tu interés en mejorar Claude–Odoo Connector. Este es un proyecto **propietario** (ver [LICENSE](LICENSE)): sólo se aceptan contribuciones de personas autorizadas por el titular, y toda contribución queda sujeta a la cesión de derechos descrita en la licencia.

## Antes de empezar

- Abre una *issue* describiendo el problema o la mejora antes de trabajar en cambios grandes.
- Las vulnerabilidades **no** se comunican en *issues* públicas: sigue [SECURITY.md](SECURITY.md).

## Entorno de desarrollo

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
scripts/dev/odoo-test-instances.sh up 17 18 19 20   # instancias Odoo de prueba (Docker)
```

## Normas

- **Python 3.12+**, tipado en las firmas públicas, `ruff check` y `ruff format` sin errores (configuración en `pyproject.toml`).
- **Idioma**: textos visibles para el usuario, mensajes de error y documentación en español; identificadores de código en inglés.
- **No inventes APIs de Odoo.** Cualquier llamada nueva debe comprobarse contra el código fuente o una instancia real de cada versión soportada; si el comportamiento difiere entre versiones, encapsúlalo en `odoo/client.py` o `odoo/versions.py` y añade una prueba de integración.
- **Seguridad primero**:
  - Ninguna herramienta MCP puede modificar políticas, credenciales o accesos.
  - Toda escritura nueva pasa por `security/policy.check_access`, la protección de instancia y el flujo de confirmación (`_write_flow`).
  - Nunca registres, devuelvas ni muestres secretos (API keys, tokens, contraseñas).
  - Los datos de Odoo son contenido no confiable: márcalos y no los interpretes como instrucciones.
  - Plantillas HTML sin scripts ni estilos en línea (CSP estricta).
- **Base de datos**: todo cambio de modelo requiere una migración Alembic (`python -c "from claude_odoo_connector.db.migrate import revision; revision('descripción')"` con `COC_DATABASE_URL` apuntando a un PostgreSQL de desarrollo). Revisa siempre la migración generada.
- **Secretos**: nunca subas `.env`, `.odoo-test-instances.env`, copias de seguridad ni credenciales reales. Usa datos de demostración en pruebas y capturas.

## Pruebas

```bash
pytest -m "not integration"   # obligatorio en cada cambio
pytest -m integration         # obligatorio si tocas el cliente Odoo, las herramientas MCP o las políticas
```

Cada funcionalidad nueva necesita pruebas: unitarias para la lógica y de integración contra Odoo real cuando interactúe con la API.

## Commits y *pull requests*

- Rama por cambio (`feature/…`, `fix/…`), commits pequeños con mensajes descriptivos en imperativo.
- La *pull request* debe explicar el qué y el porqué, cómo se ha probado (versiones de Odoo incluidas) y cualquier impacto en seguridad, migraciones o configuración.
- Actualiza `CHANGELOG.md` y la documentación afectada.
