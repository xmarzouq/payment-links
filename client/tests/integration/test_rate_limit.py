import os

import pytest
from httpx import ASGITransport, AsyncClient
from support import (
    clear_rate_limit_keys,
    seed_dev_merchants_for_tests,
    upgrade_app_database,
)

from app.core.config import get_settings
from app.main import create_app


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _merchants_and_counters() -> None:
    await seed_dev_merchants_for_tests()
    await clear_rate_limit_keys()


def _merchant_a_headers() -> dict[str, str]:
    return {"X-API-Key": os.environ["DEV_MERCHANT_A_API_KEY"]}


async def test_under_limit_allows(client, monkeypatch) -> None:
    monkeypatch.setenv("MERCHANT_RATE_LIMIT_MAX", "5")
    get_settings.cache_clear()
    headers = _merchant_a_headers()
    first = await client.get("/payment-links", headers=headers)
    second = await client.get("/payment-links", headers=headers)
    assert first.status_code != 429
    assert second.status_code != 429


async def test_over_limit_returns_429(client, monkeypatch) -> None:
    monkeypatch.setenv("MERCHANT_RATE_LIMIT_MAX", "2")
    get_settings.cache_clear()
    headers = _merchant_a_headers()
    first = await client.get("/payment-links", headers=headers)
    second = await client.get("/payment-links", headers=headers)
    third = await client.get("/payment-links", headers=headers)
    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.json()["detail"]["code"] == "rate_limited"
    assert "Retry-After" in third.headers


async def _get_with_redis(headers: dict[str, str]):
    application = create_app()
    async with application.router.lifespan_context(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            return await http.get("/payment-links", headers=headers)


async def test_redis_down_merchant_route_returns_503(monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6399/1")
    get_settings.cache_clear()
    response = await _get_with_redis(_merchant_a_headers())
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "redis_unavailable"


async def test_unknown_key_does_not_need_redis(monkeypatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6399/1")
    get_settings.cache_clear()
    response = await _get_with_redis({"X-API-Key": "not-a-real-key-value"})
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_api_key"
