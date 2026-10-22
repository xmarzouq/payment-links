import os
from collections.abc import AsyncGenerator
from uuid import UUID

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from support import (
    clear_rate_limit_keys,
    delete_payment_links,
    load_link,
    load_merchant,
    seed_dev_merchants_for_tests,
    upgrade_app_database,
)

from app.core.config import get_settings
from app.db.seed import seed_dev_merchants
from app.db.session import close_database, get_session_factory, open_database
from app.models.merchant import Merchant


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _merchants() -> None:
    await seed_dev_merchants_for_tests()
    await clear_rate_limit_keys()
    await delete_payment_links()


@pytest.fixture
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    open_database()
    factory = get_session_factory()
    async with factory() as session:
        try:
            yield session
        finally:
            await session.rollback()
    await close_database()


async def test_missing_api_key_is_401(client):
    response = await client.get("/payment-links")
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "missing_api_key"


async def test_unknown_api_key_is_401(client):
    response = await client.get(
        "/payment-links",
        headers={"X-API-Key": "not-a-real-key-value"},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_api_key"


async def test_prod_does_not_seed(monkeypatch, db_session):
    await db_session.execute(delete(Merchant))
    await db_session.commit()
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.delenv("DEV_MERCHANT_A_API_KEY", raising=False)
    monkeypatch.delenv("DEV_MERCHANT_B_API_KEY", raising=False)
    get_settings.cache_clear()
    await seed_dev_merchants()
    count = await db_session.scalar(select(func.count()).select_from(Merchant))
    assert count == 0


async def test_known_dev_key_resolves_merchant_a(client):
    settings = get_settings()
    response = await client.post(
        "/payment-links",
        headers={
            "X-API-Key": os.environ["DEV_MERCHANT_A_API_KEY"],
            "Idempotency-Key": "auth-resolves-merchant-a",
        },
        json={
            "reference": "auth-resolves-a",
            "amount": 15000,
            "currency": "EGP",
            "description": "Resolve merchant A",
        },
    )
    assert response.status_code == 201
    stored = await load_link(UUID(response.json()["id"]))
    assert stored is not None
    assert stored.merchant_id == settings.dev_merchant_a_id
    merchant = await load_merchant(stored.merchant_id)
    assert merchant is not None
    assert merchant.display_name == "Dev Merchant A"
    assert merchant.key_id == settings.dev_merchant_a_key_id
