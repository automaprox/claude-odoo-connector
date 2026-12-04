"""Validación de URLs de instancias Odoo (mitigación de SSRF)."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


class UnsafeUrlError(ValueError):
    pass


def normalize_odoo_url(url: str) -> str:
    url = (url or "").strip()
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeUrlError("La URL debe empezar por https:// (o http:// en entornos de prueba).")
    if not parts.hostname:
        raise UnsafeUrlError("La URL no contiene un nombre de host válido.")
    if parts.username or parts.password:
        raise UnsafeUrlError("No incluyas credenciales en la URL.")
    path = parts.path.rstrip("/")
    # Se admite la URL copiada del navegador (…/web#…, …/odoo/…, …/web/login?db=…): se queda la raíz.
    for suffix in ("/web", "/odoo", "/web/login"):
        if path == suffix or path.startswith(suffix + "/"):
            path = ""
            parts = parts._replace(query="", fragment="")
            break
    if parts.query or parts.fragment:
        raise UnsafeUrlError("La URL no debe contener parámetros ni fragmentos.")
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{parts.hostname.lower()}{port}{path}"


def _is_private(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


async def check_url_allowed(url: str, *, allow_private: bool, allow_http: bool) -> str:
    """Normaliza y valida la URL. Resuelve el host y rechaza destinos internos si no se permiten."""
    url = normalize_odoo_url(url)
    parts = urlsplit(url)
    if parts.scheme == "http" and not allow_http:
        raise UnsafeUrlError(
            "Por seguridad se exige HTTPS para conectar con Odoo (la API key viajaría sin cifrar). "
            "Para entornos de prueba activa COC_ODOO_ALLOW_INSECURE_HTTP."
        )
    if allow_private:
        return url
    host = parts.hostname or ""
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeUrlError(f"No se puede resolver el host '{host}'.") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if _is_private(ip):
            raise UnsafeUrlError(
                f"El host '{host}' resuelve a una dirección interna ({ip}). "
                "Si es intencionado, activa COC_ODOO_ALLOW_PRIVATE_NETWORKS."
            )
    return url
