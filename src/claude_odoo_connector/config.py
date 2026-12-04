"""Configuración del sistema a partir de variables de entorno (prefijo ``COC_``).

Los secretos del sistema (clave de sesión, claves de cifrado, contraseña de base de datos)
sólo se leen de variables de entorno: nunca se guardan en la base de datos ni en el repositorio.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="COC_", env_file=".env", extra="ignore")

    # --- General ---
    environment: Literal["production", "development", "test"] = "production"
    public_url: str = Field(
        "http://localhost:8000",
        description="URL pública (HTTPS en producción) con la que Claude y los navegadores acceden al servicio.",
    )
    log_level: str = "INFO"
    data_dir: Path = Path("/data")

    # --- Secretos (obligatorios en producción) ---
    secret_key: str = Field("", description="Clave para firmar sesiones del panel y enlaces de descarga.")
    encryption_keys: str = Field(
        "",
        description="Claves Fernet separadas por comas. La primera cifra; todas descifran (rotación).",
    )

    # --- Base de datos ---
    database_url: str = "postgresql+asyncpg://coc:coc@db:5432/coc"

    # --- MCP ---
    mcp_path: str = "/mcp"
    mcp_oauth_enabled: bool = True
    mcp_static_tokens_enabled: bool = True
    oauth_access_token_ttl: int = 3600
    oauth_refresh_token_ttl: int = 60 * 60 * 24 * 30
    mcp_allowed_hosts: str = Field(
        "",
        description="Hosts permitidos (cabecera Host) para el endpoint MCP; vacío = derivado de public_url.",
    )

    # --- Panel ---
    session_max_age: int = 60 * 60 * 8
    login_max_attempts: int = 5
    login_lockout_seconds: int = 900
    bootstrap_admin_email: str = ""
    bootstrap_admin_password: str = ""

    # --- Odoo ---
    odoo_timeout: float = 60.0
    odoo_verify_tls: bool = True
    odoo_allow_private_networks: bool = Field(
        False,
        description="Permite registrar instancias Odoo en IPs privadas/locales (desactivado: mitiga SSRF).",
    )
    odoo_allow_insecure_http: bool = Field(
        False,
        description="Permite URLs http:// (sin TLS) para Odoo. Sólo para pruebas o redes internas.",
    )
    fields_cache_ttl: int = 600

    # --- Informes ---
    report_link_ttl: int = 60 * 60 * 24
    max_report_rows: int = 5000

    @field_validator("public_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    @property
    def reports_dir(self) -> Path:
        return self.data_dir / "reports"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    @property
    def mcp_resource_url(self) -> str:
        return f"{self.public_url}{self.mcp_path}"

    def validate_for_runtime(self) -> list[str]:
        """Devuelve problemas de configuración que impiden arrancar de forma segura."""
        problems: list[str] = []
        if len(self.secret_key) < 32:
            problems.append("COC_SECRET_KEY debe tener al menos 32 caracteres.")
        if not self.encryption_keys:
            problems.append("COC_ENCRYPTION_KEYS es obligatoria (genera una con `coc generate-key`).")
        if self.is_production and not self.public_url.startswith("https://"):
            problems.append("En producción COC_PUBLIC_URL debe empezar por https://.")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
