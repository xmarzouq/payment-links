from uuid import UUID

import pytest
from support import (
    count_links,
    load_link,
    merchant_headers,
    post_link,
    prepare_merchant_api,
    upgrade_app_database,
)

from app.schemas.payment_link import PaymentLinkCreate
from app.utils.hashing import canonical_create_sha256


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _ready() -> None:
    await prepare_merchant_api()


async def test_create_returns_201(client) -> None:
    response = await post_link(client, "a", "idem-create-1", "ref-create-1")
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "pending"
    assert body["amount"] == 15000
    assert body["currency"] == "EGP"
    assert body["reference"] == "ref-create-1"
    assert body["description"] == "Create link"
    assert "merchant_id" not in body
    assert "idempotency_key" not in body
    assert "request_sha256" not in body
    stored = await load_link(UUID(body["id"]))
    assert stored is not None
    expected = PaymentLinkCreate(
        reference="ref-create-1",
        amount=15000,
        currency="EGP",
        description="Create link",
    )
    assert stored.request_sha256 == canonical_create_sha256(expected)
    assert stored.amount == 15000
    assert await count_links() == 1


async def test_currency_usd_is_422(client) -> None:
    response = await post_link(
        client,
        "a",
        "idem-usd",
        "ref-usd",
        currency="USD",
    )
    assert response.status_code == 422
    assert await count_links() == 0


async def test_string_amount_is_422(client) -> None:
    response = await client.post(
        "/payment-links",
        headers=merchant_headers("a", "idem-string-amount"),
        json={
            "reference": "ref-string-amount",
            "amount": "15000",
            "currency": "EGP",
            "description": "Create link",
        },
    )
    assert response.status_code == 422
    assert await count_links() == 0


async def test_unknown_field_is_422(client) -> None:
    response = await post_link(
        client,
        "a",
        "idem-unknown-field",
        "ref-unknown-field",
        extra={"note": "nope"},
    )
    assert response.status_code == 422
    assert await count_links() == 0


async def test_migref_prefix_is_422(client) -> None:
    response = await post_link(
        client,
        "a",
        "idem-migref",
        "migref_should_fail",
    )
    assert response.status_code == 422
    assert await count_links() == 0


async def test_naive_expires_at_is_422(client) -> None:
    response = await post_link(
        client,
        "a",
        "idem-naive-expiry",
        "ref-naive-expiry",
        expires_at="2020-01-01T00:00:00",
    )
    assert response.status_code == 422
    assert await count_links() == 0


async def test_past_expires_at_is_stored_pending(client) -> None:
    created = await post_link(
        client,
        "a",
        "idem-past-expiry",
        "ref-past-expiry",
        expires_at="2020-01-01T00:00:00Z",
    )
    assert created.status_code == 201
    body = created.json()
    assert body["status"] == "pending"
    fetched = await client.get(
        f"/payment-links/{body['id']}",
        headers=merchant_headers("a"),
    )
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "pending"
