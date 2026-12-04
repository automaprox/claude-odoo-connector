import asyncio
import re

import pytest
from cryptography.fernet import Fernet

from claude_odoo_connector.config import Settings


@pytest.fixture
def settings(tmp_path, monkeypatch):
    # Aislamiento: ni el fichero .env local ni variables COC_* del entorno afectan a los tests.
    import os

    for name in list(os.environ):
        if name.startswith("COC_"):
            monkeypatch.delenv(name, raising=False)
    return Settings(
        _env_file=None,
        environment="test",
        public_url="http://localhost",
        database_url=f"sqlite+aiosqlite:///{tmp_path}/coc.db",
        secret_key="x" * 48,
        encryption_keys=Fernet.generate_key().decode(),
        data_dir=tmp_path / "data",
    )


@pytest.fixture
def app_client(settings):
    """Aplicación completa (panel + MCP) sobre SQLite, con el esquema creado."""
    from fastapi.testclient import TestClient
    from sqlalchemy.ext.asyncio import create_async_engine

    from claude_odoo_connector.db.models import Base
    from claude_odoo_connector.main import create_app

    async def create_schema():
        engine = create_async_engine(settings.database_url)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await engine.dispose()

    asyncio.run(create_schema())
    app = create_app(settings)
    with TestClient(app, base_url="http://localhost") as client:
        yield client


def csrf_of(html: str) -> str:
    m = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert m, "no se encontró el token CSRF"
    return m.group(1)
