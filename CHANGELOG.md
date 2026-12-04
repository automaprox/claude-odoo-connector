# Historial de cambios

El formato sigue [Keep a Changelog](https://keepachangelog.com/es-ES/1.1.0/) y el proyecto usa [versionado semántico](https://semver.org/lang/es/).

## [1.0.0] — 2026-12-04

### Añadido
- Servidor MCP (*Streamable HTTP*) con 24 herramientas de instancias, descubrimiento, lectura, agregación, escritura, confirmaciones e informes, y dos *prompts*.
- Gestión multiinstancia con instancia activa por usuario y sesión, protección de instancia en las escrituras y auditoría de cambios de instancia.
- Cliente Odoo con detección de versión y soporte de JSON-2 (19+) y JSON-RPC (14–18); probado con Odoo 17, 18, 19 y 20.
- Políticas por instancia (solo lectura por defecto), ámbitos de acceso, bloqueos fijos de modelos, métodos y campos sensibles, y confirmación en el chat o aprobación en el panel.
- Autenticación OAuth 2.1 (registro dinámico, PKCE, rotación de *refresh tokens*) y tokens personales.
- Motor de informes con plantillas YAML y salida PDF, Word y Excel; cuatro plantillas incluidas; identidad corporativa; enlaces de descarga firmados.
- Panel de administración: instancias, accesos, aprobaciones, auditoría, plantillas, identidad corporativa, informes, usuarios, estado y registros.
- Despliegue con Docker Compose (PostgreSQL, Caddy con Let's Encrypt), alternativa Nginx, copias de seguridad, restauración, actualización y CLI `coc`.
