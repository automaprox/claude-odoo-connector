# Política de seguridad

## Versiones con soporte

| Versión | Soporte |
|---|---|
| 1.x | ✅ |

## Comunicar una vulnerabilidad

No abras una *issue* pública. Utiliza la función **«Report a vulnerability»** (avisos de seguridad privados) de la pestaña *Security* del repositorio en GitHub o contacta directamente con el titular del proyecto por un canal privado.

Incluye, si es posible: descripción, impacto, pasos para reproducirlo, versión afectada y una propuesta de corrección. Confirmaremos la recepción lo antes posible y te mantendremos informado hasta la publicación de la corrección. Te pedimos que no divulgues el problema hasta entonces.

## Alcance

Especialmente relevantes: exposición de credenciales de Odoo o tokens, acceso a instancias no autorizadas, elusión de políticas o confirmaciones, inyección de instrucciones que altere el comportamiento del conector, SSRF, XSS/CSRF en el panel y escalada de privilegios entre roles.

El modelo de seguridad está descrito en [docs/seguridad.md](docs/seguridad.md).
