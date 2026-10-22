import os
from collections.abc import AsyncGenerator, Iterator

import pytest
from httpx import ASGITransport, AsyncClient

_DEFAULT_DATABASE_DSN = (
    "postgresql+asyncpg://payment_links:payment_links@127.0.0.1:5432/payment_links_test"
)
_DEFAULT_REDIS_URL = "redis://127.0.0.1:6379/1"


def _require_postgres(dsn: str) -> str:
    if "sqlite" in dsn.lower():
        raise RuntimeError("Tests require PostgreSQL; refusing SQLite")
    return dsn


_database_dsn = _require_postgres(
    os.environ.get("TEST_DATABASE_DSN", _DEFAULT_DATABASE_DSN)
)
os.environ["TEST_DATABASE_DSN"] = _database_dsn
os.environ["DATABASE_DSN"] = _database_dsn
os.environ["TEST_REDIS_URL"] = os.environ.get("TEST_REDIS_URL", _DEFAULT_REDIS_URL)
os.environ["REDIS_URL"] = os.environ["TEST_REDIS_URL"]
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("LOG_LEVEL", "INFO")
os.environ.setdefault("WEBHOOK_HMAC_SECRET", "dev-only-webhook-hmac")
os.environ.setdefault("DEV_MERCHANT_A_API_KEY", "dev-only-merchant-a-key")
os.environ.setdefault("DEV_MERCHANT_B_API_KEY", "dev-only-merchant-b-key")

from app.core.config import get_settings
from app.main import create_app


@pytest.fixture(autouse=True)
def clear_settings_cache() -> Iterator[None]:
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
async def client(clear_settings_cache: None) -> AsyncGenerator[AsyncClient, None]:
    application = create_app()
    async with application.router.lifespan_context(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            yield http
