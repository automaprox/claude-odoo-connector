"""Panel web y autenticación MCP de extremo a extremo sobre la aplicación real (SQLite)."""

import json

from claude_odoo_connector.state import get_state
from tests.conftest import csrf_of

PASSWORD = "Prueba-Segura-2026"
INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def _setup_admin(client):
    page = client.get("/setup")
    assert page.status_code == 200
    data = {"csrf_token": csrf_of(page.text), "name": "Admin", "email": "admin@example.com",
            "password": PASSWORD, "password2": PASSWORD}  # fmt: skip
    # Sin el código de configuración de un solo uso no se puede crear el administrador.
    bad = client.post("/setup", data={**data, "setup_code": "NOPE"}, follow_redirects=False)
    assert bad.status_code == 400 and "Código de configuración incorrecto" in bad.text
    code = get_state().setup_code
    ok = client.post("/setup", data={**data, "setup_code": code}, follow_redirects=False)
    assert ok.status_code == 303
    assert get_state().setup_code is None


def test_health_and_security_headers(app_client):
    r = app_client.get("/healthz")
    assert r.status_code == 200 and r.json()["status"] == "ok"
    assert app_client.get("/readyz").json()["database"] == "ok"
    r = app_client.get("/login")
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["x-frame-options"] == "DENY"


def test_panel_requires_login(app_client):
    _setup_admin(app_client)
    app_client.cookies.clear()
    for path in ("/", "/connections", "/audit", "/settings", "/access"):
        r = app_client.get(path, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/login")
    # /setup deja de estar disponible cuando ya hay usuarios
    assert app_client.get("/setup", follow_redirects=False).headers["location"] == "/login"


def test_login_csrf_and_lockout(app_client, settings):
    _setup_admin(app_client)
    app_client.cookies.clear()
    page = app_client.get("/login")
    r = app_client.post(
        "/login", data={"email": "admin@example.com", "password": PASSWORD}, follow_redirects=False
    )
    assert r.status_code == 403  # sin token CSRF
    token = csrf_of(page.text)
    for _ in range(settings.login_max_attempts):
        app_client.post(
            "/login", data={"csrf_token": token, "email": "admin@example.com", "password": "mala"}
        )
    r = app_client.post(
        "/login", data={"csrf_token": token, "email": "admin@example.com", "password": PASSWORD}
    )
    assert r.status_code == 403 and "bloqueada" in r.text


def test_connection_form_rejects_unsafe_url_and_never_shows_key(app_client):
    _setup_admin(app_client)
    page = app_client.get("/connections/new")
    r = app_client.post("/connections/new", data={
        "csrf_token": csrf_of(page.text), "name": "Interna", "url": "https://127.0.0.1", "database": "db",
        "username": "admin", "api_key": "clave-super-secreta-123", "declared_version": "auto", "transport": "auto",
    })  # fmt: skip
    assert r.status_code in (200, 400)
    assert "clave-super-secreta-123" not in r.text
    assert r.status_code == 400 and "dirección interna" in r.text


def test_mcp_requires_token_and_accepts_pat(app_client):
    r = app_client.post("/mcp", content=json.dumps(INIT), headers=MCP_HEADERS)
    assert r.status_code == 401 and "resource_metadata" in r.headers["www-authenticate"]
    r = app_client.post(
        "/mcp", content=json.dumps(INIT), headers={**MCP_HEADERS, "Authorization": "Bearer coc_pat_falso"}
    )
    assert r.status_code == 401

    _setup_admin(app_client)
    page = app_client.get("/access")
    r = app_client.post("/access/tokens", data={"csrf_token": csrf_of(page.text), "name": "pruebas",
                                                "all_connections": "on", "expires_days": "30"})  # fmt: skip
    token = r.text.split('id="tok">')[1].split("<")[0].strip()
    assert token.startswith("coc_pat_")
    assert token not in app_client.get("/access").text  # se muestra una única vez

    r = app_client.post(
        "/mcp", content=json.dumps(INIT), headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 200 and "Claude" in r.text and "Odoo" in r.text

    # Revocar el token lo invalida inmediatamente
    page = app_client.get("/access")
    from sqlalchemy import select  # noqa: PLC0415

    from claude_odoo_connector.db.models import McpToken
    from claude_odoo_connector.db.session import session_scope

    async def token_id():
        async with session_scope() as s:
            return (await s.execute(select(McpToken.id))).scalar_one()

    tid = app_client.portal.call(token_id) if hasattr(app_client, "portal") and app_client.portal else None
    if tid is None:
        import anyio

        tid = anyio.run(token_id)
    app_client.post(f"/access/tokens/{tid}/revoke", data={"csrf_token": csrf_of(page.text)})
    r = app_client.post(
        "/mcp", content=json.dumps(INIT), headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    )
    assert r.status_code == 401


def test_oauth_metadata(app_client):
    meta = app_client.get("/.well-known/oauth-authorization-server").json()
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert {"odoo:read", "odoo:write"} <= set(meta["scopes_supported"])
    prm = app_client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert prm["resource"] == "http://localhost/mcp"


def test_templates_edit_deactivate_and_preview(app_client):
    import re

    _setup_admin(app_client)
    listing = app_client.get("/templates")
    tid = re.search(r'href="/templates/(\d+)"', listing.text).group(1)
    page = app_client.get(f"/templates/{tid}")
    spec = re.search(r'<textarea[^>]*name="spec"[^>]*>(.*?)</textarea>', page.text, re.S).group(1)
    import html

    name = re.search(r'name="name"[^>]*value="([^"]*)"', page.text).group(1)
    r = app_client.post(f"/templates/{tid}", data={"csrf_token": csrf_of(page.text), "name": html.unescape(name),
                                                  "spec": html.unescape(spec), "branding_id": ""})  # fmt: skip
    assert r.status_code == 200
    assert "inactiva" in app_client.get("/templates").text
    page = app_client.get(f"/templates/{tid}")
    r = app_client.post(f"/templates/{tid}/preview", data={"csrf_token": csrf_of(page.text)})
    assert (
        r.status_code == 200 and r.headers["content-type"] == "application/pdf" and r.content[:4] == b"%PDF"
    )


def test_panel_admin_actions(app_client):
    import re

    _setup_admin(app_client)
    # Identidad corporativa con logotipo PNG y SVG malicioso rechazado
    page = app_client.get("/branding")
    png = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
           b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")  # fmt: skip
    r = app_client.post("/branding", data={"csrf_token": csrf_of(page.text), "name": "Marca", "company_name": "ACME",
                        "primary_color": "#112233", "accent_color": "red;}", "is_default": "on"},
                        files={"logo": ("logo.png", png, "image/png")})  # fmt: skip
    assert r.status_code == 200 and "ACME" in r.text
    bid = re.search(r"/branding/(\d+)/logo", r.text).group(1)
    logo = app_client.get(f"/branding/{bid}/logo")
    assert logo.status_code == 200 and logo.content == png
    assert "sandbox" in logo.headers["content-security-policy"]
    bad_logos = [
        b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"></svg>',
        b'<svg xmlns="http://www.w3.org/2000/svg"><image href="https://evil.example/x.png"/></svg>',
        b"GIF89a no es un formato admitido",
    ]
    for bad in bad_logos:
        page = app_client.get("/branding")
        r = app_client.post("/branding", data={"csrf_token": csrf_of(page.text), "name": "Mala", "company_name": "X"},
                            files={"logo": ("x.svg", bad, "image/svg+xml")})  # fmt: skip
        assert "no se admite" in r.text or "debe ser PNG" in r.text
    assert "Mala" not in app_client.get("/branding").text

    # Usuarios: alta de un operador
    page = app_client.get("/users")
    r = app_client.post("/users", data={"csrf_token": csrf_of(page.text), "name": "Ana", "email": "ana@example.com",
                                        "role": "operator", "is_active": "on", "password": "Operadora-Segura-1"})  # fmt: skip
    assert "ana@example.com" in app_client.get("/users").text

    # Cambio de contraseña propio: invalida la sesión actual
    page = app_client.get("/account")
    app_client.post("/account/password", data={"csrf_token": csrf_of(page.text), "current": PASSWORD,
                                               "new": "Nueva-Contraseña-2026", "new2": "Nueva-Contraseña-2026"})  # fmt: skip
    page = app_client.get("/login")
    r = app_client.post("/login", data={"csrf_token": csrf_of(page.text), "email": "admin@example.com",
                                        "password": "Nueva-Contraseña-2026"}, follow_redirects=False)  # fmt: skip
    assert r.status_code == 303

    # Auditoría: listado, detalle y exportación CSV
    audit = app_client.get("/audit")
    assert "setup_admin" in audit.text and "login" in audit.text
    csv = app_client.get("/audit/export.csv")
    assert csv.status_code == 200 and csv.text.lstrip("﻿").startswith("fecha;")
    assert app_client.get("/settings").status_code == 200
    assert app_client.get("/help").status_code == 200
