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


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _ready() -> None:
    await prepare_merchant_api()


async def test_replay_same_key_same_body_returns_200(client) -> None:
    first = await post_link(client, "a", "idem-replay-1", "ref-replay-1")
    second = await post_link(client, "a", "idem-replay-1", "ref-replay-1")
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert await count_links() == 1


async def test_same_key_different_amount_returns_409(client) -> None:
    first = await post_link(client, "a", "idem-amount-1", "ref-amount-1")
    second = await post_link(
        client,
        "a",
        "idem-amount-1",
        "ref-amount-1",
        amount=15001,
    )
    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "idempotency_conflict"
    stored = await load_link(UUID(first.json()["id"]))
    assert stored is not None
    assert stored.amount == 15000
    assert await count_links() == 1


async def test_validation_does_not_consume_key(client) -> None:
    rejected = await post_link(
        client,
        "a",
        "idem-validation-1",
        "ref-validation-1",
        amount=0,
    )
    assert rejected.status_code == 422
    assert await count_links() == 0
    created = await post_link(
        client,
        "a",
        "idem-validation-1",
        "ref-validation-1",
        amount=15000,
    )
    assert created.status_code == 201
    assert await count_links() == 1


async def test_same_reference_different_key_returns_409(client) -> None:
    first = await post_link(client, "a", "idem-ref-first", "ref-shared-key")
    second = await post_link(client, "a", "idem-ref-second", "ref-shared-key")
    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "reference_conflict"
    assert await count_links() == 1
    assert await count_links(idempotency_key="idem-ref-first") == 1
    assert await count_links(idempotency_key="idem-ref-second") == 0


async def test_missing_idempotency_key_is_422(client) -> None:
    response = await client.post(
        "/payment-links",
        headers=merchant_headers("a"),
        json={
            "reference": "ref-missing-key",
            "amount": 15000,
            "currency": "EGP",
            "description": "Create link",
        },
    )
    assert response.status_code == 422
    assert await count_links() == 0
