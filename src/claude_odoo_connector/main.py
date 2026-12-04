"""Punto de entrada ASGI: panel de administración + servidor MCP (Streamable HTTP) + OAuth."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from starlette.middleware.sessions import SessionMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from . import __version__
from .bootstrap import bootstrap
from .config import Settings, get_settings
from .connections.service import ConnectionRegistry
from .db.session import dispose_engine, init_engine, session_scope
from .logging_setup import setup_logging
from .mcp_server.server import build_mcp_server
from .reports.service import ReportEngine
from .security.crypto import SecretBox
from .security.mcp_auth import ConnectorOAuthProvider, ConnectorTokenVerifier
from .security.policy import SCOPE_READ, SCOPE_WRITE
from .state import AppState, set_state
from .web.deps import LoginRequired, render
from .web.routes import access, auth, connections, ops, reports_admin, system

logger = logging.getLogger("coc")
STATIC_DIR = Path(__file__).parent / "web" / "static"


class SecurityHeadersMiddleware:
    """Cabeceras de seguridad para el panel (CSP estricta, sin recursos externos)."""

    CSP = (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    )

    def __init__(self, app: ASGIApp, https: bool):
        self.app = app
        self.https = https

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {k.lower() for k, _ in headers}
                extra = {
                    b"x-content-type-options": b"nosniff",
                    b"x-frame-options": b"DENY",
                    b"referrer-policy": b"same-origin",
                    b"permissions-policy": b"camera=(), microphone=(), geolocation=()",
                }
                if b"content-security-policy" not in existing:
                    extra[b"content-security-policy"] = self.CSP.encode()
                if self.https:
                    extra[b"strict-transport-security"] = b"max-age=31536000; includeSubDomains"
                for k, v in extra.items():
                    if k not in existing:
                        headers.append((k, v))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, send_wrapper)


def _transport_security(settings: Settings) -> TransportSecuritySettings:
    host = urlsplit(settings.public_url).netloc
    hosts = {host, host.split(":")[0], "localhost:*", "127.0.0.1:*"}
    hosts |= {h.strip() for h in settings.mcp_allowed_hosts.split(",") if h.strip()}
    origins = {settings.public_url, "https://claude.ai", "https://claude.com", "http://localhost:*",
               "http://127.0.0.1:*"}  # fmt: skip
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=sorted(hosts), allowed_origins=sorted(origins)
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    problems = settings.validate_for_runtime()
    if problems:
        raise RuntimeError("Configuración incompleta: " + " ".join(problems))
    setup_logging(settings.log_level, settings.logs_dir if settings.environment != "test" else None)

    box = SecretBox(settings.encryption_keys)
    state = AppState(settings=settings, box=box, registry=ConnectionRegistry(settings, box),
                     reports=ReportEngine(settings))  # fmt: skip
    set_state(state)

    auth_settings = AuthSettings(
        issuer_url=settings.public_url,
        resource_server_url=settings.mcp_resource_url,
        service_documentation_url=f"{settings.public_url}/help",
        client_registration_options=ClientRegistrationOptions(
            enabled=settings.mcp_oauth_enabled,
            valid_scopes=[SCOPE_READ, SCOPE_WRITE],
            default_scopes=[SCOPE_READ, SCOPE_WRITE],
        ),  # fmt: skip
        revocation_options=RevocationOptions(enabled=True),
        required_scopes=[SCOPE_READ],
        validate_token_resource=False,  # el verificador comprueba el recurso (RFC 8707) por sí mismo
    )
    if settings.mcp_oauth_enabled:
        mcp = build_mcp_server(auth=auth_settings, auth_server_provider=ConnectorOAuthProvider(settings))
    else:
        mcp = build_mcp_server(auth=auth_settings, token_verifier=ConnectorTokenVerifier(settings))
    mcp_app = mcp.streamable_http_app(
        streamable_http_path=settings.mcp_path,
        transport_security=_transport_security(settings),
        host="0.0.0.0",  # noqa: S104 - la protección DNS rebinding se configura explícitamente
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        init_engine(settings.database_url)
        settings.reports_dir.mkdir(parents=True, exist_ok=True)
        async with session_scope() as s:
            await state.reports.seed_builtin(s)
            state.setup_code = await bootstrap(s, settings)
        logger.info("Claude–Odoo Connector %s iniciado. MCP en %s", __version__, settings.mcp_resource_url)
        async with mcp.session_manager.run():
            yield
        await state.registry.aclose()
        await dispose_engine()

    app = FastAPI(title="Claude–Odoo Connector", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None, openapi_url=None)  # fmt: skip
    app.state.mcp = mcp

    @app.exception_handler(LoginRequired)
    async def _login_required(request: Request, exc: LoginRequired):
        from urllib.parse import quote

        return RedirectResponse(f"/login?next={quote(exc.next_url)}", status_code=303)

    @app.exception_handler(HTTPException)
    async def _http_error(request: Request, exc: HTTPException):
        if request.url.path.startswith(
            ("/d/", "/healthz", "/readyz")
        ) or "text/html" not in request.headers.get("accept", ""):
            from fastapi.responses import JSONResponse

            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        return await render(request, "error.html", None, status=exc.status_code, detail=exc.detail,
                            status_code=exc.status_code)  # fmt: skip

    for module in (system, auth, ops, connections, access, reports_admin):
        app.include_router(module.router)
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    # El resto de rutas (/mcp, /.well-known/*, /authorize, /token, /register, /revoke) las sirve el SDK MCP.
    app.mount("/", mcp_app)

    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        session_cookie="coc_session",
        max_age=settings.session_max_age,
        same_site="lax",
        https_only=settings.public_url.startswith("https://"),
    )
    app.add_middleware(SecurityHeadersMiddleware, https=settings.public_url.startswith("https://"))
    return app


def app_factory() -> FastAPI:  # usado por uvicorn --factory
    return create_app()
