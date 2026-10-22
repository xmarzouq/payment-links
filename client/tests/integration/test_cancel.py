from uuid import UUID

import pytest
from support import (
    load_link,
    merchant_headers,
    post_link,
    prepare_merchant_api,
    session_scope,
    set_link_status,
    upgrade_app_database,
)

from app.core.config import get_settings
from app.models.payment_link import PaymentLink, PaymentLinkStatus


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _ready() -> None:
    await prepare_merchant_api()


async def _cancel(client, link_id: str, merchant: str = "a"):
    return await client.post(
        f"/payment-links/{link_id}/cancel",
        headers=merchant_headers(merchant),
    )


async def test_cancel_pending_returns_200(client) -> None:
    created = await post_link(client, "a", "idem-cancel-pending", "ref-cancel-pending")
    assert created.status_code == 201
    link_id = created.json()["id"]
    cancelled = await _cancel(client, link_id)
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "cancelled"


async def test_cancel_paid_returns_409(client) -> None:
    settings = get_settings()
    created = await post_link(client, "a", "idem-cancel-paid", "ref-cancel-paid")
    link_id = UUID(created.json()["id"])
    async with session_scope() as session:
        row = await session.get(PaymentLink, link_id)
        assert row is not None
        updated_before = row.updated_at
    await set_link_status(link_id, settings.dev_merchant_a_id, PaymentLinkStatus.PAID)
    cancelled = await _cancel(client, str(link_id))
    assert cancelled.status_code == 409
    assert cancelled.json()["detail"]["code"] == "not_cancellable"
    assert cancelled.json()["detail"]["status"] == "paid"
    stored = await load_link(link_id)
    assert stored is not None
    assert stored.status == "paid"
    async with session_scope() as session:
        row = await session.get(PaymentLink, link_id)
        assert row is not None
        assert row.updated_at == updated_before


async def test_cancel_failed_returns_409(client) -> None:
    settings = get_settings()
    created = await post_link(client, "a", "idem-cancel-failed", "ref-cancel-failed")
    link_id = UUID(created.json()["id"])
    await set_link_status(link_id, settings.dev_merchant_a_id, PaymentLinkStatus.FAILED)
    cancelled = await _cancel(client, str(link_id))
    assert cancelled.status_code == 409
    assert cancelled.json()["detail"]["code"] == "not_cancellable"
    assert cancelled.json()["detail"]["status"] == "failed"
    stored = await load_link(link_id)
    assert stored is not None
    assert stored.status == "failed"


async def test_cancel_again_returns_409(client) -> None:
    created = await post_link(client, "a", "idem-cancel-again", "ref-cancel-again")
    link_id = created.json()["id"]
    first = await _cancel(client, link_id)
    assert first.status_code == 200
    second = await _cancel(client, link_id)
    assert second.status_code == 409
    assert second.json()["detail"]["code"] == "not_cancellable"
    assert second.json()["detail"]["status"] == "cancelled"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "cancelled"


async def test_cancel_past_expiry_commits_expired(client) -> None:
    created = await post_link(
        client,
        "a",
        "idem-cancel-expired",
        "ref-cancel-expired",
        expires_at="2020-01-01T00:00:00Z",
    )
    assert created.status_code == 201
    link_id = created.json()["id"]
    cancelled = await _cancel(client, link_id)
    assert cancelled.status_code == 409
    detail = cancelled.json()["detail"]
    assert detail["code"] == "not_cancellable"
    assert detail["status"] == "expired"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "expired"


async def test_cancel_other_merchant_is_404(client) -> None:
    created = await post_link(client, "a", "idem-cancel-tenant", "ref-cancel-tenant")
    link_id = created.json()["id"]
    cancelled = await _cancel(client, link_id, merchant="b")
    assert cancelled.status_code == 404
    assert cancelled.json()["detail"]["code"] == "not_found"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "pending"


async def test_get_does_not_lazy_expire(client) -> None:
    created = await post_link(
        client,
        "a",
        "idem-get-no-expire",
        "ref-get-no-expire",
        expires_at="2020-01-01T00:00:00Z",
    )
    assert created.status_code == 201
    link_id = created.json()["id"]
    fetched = await client.get(
        f"/payment-links/{link_id}",
        headers=merchant_headers("a"),
    )
    assert fetched.status_code == 200
    assert fetched.json()["status"] == "pending"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "pending"
