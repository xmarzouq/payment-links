from datetime import UTC, datetime
from uuid import UUID

import pytest
from support import (
    merchant_headers,
    prepare_merchant_api,
    session_scope,
    set_link_status,
    upgrade_app_database,
)

from app.core.config import get_settings
from app.db.repos.payment_links import PaymentLinkRepository
from app.models.payment_link import PaymentLinkStatus

_DIGEST = "ab" * 32


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _ready() -> None:
    await prepare_merchant_api()


async def _insert(
    *,
    link_id: UUID,
    reference: str,
    idempotency_key: str,
    created_at: datetime,
) -> None:
    settings = get_settings()
    repository = PaymentLinkRepository()
    async with session_scope() as session:
        await repository.insert_new(
            session,
            merchant_id=settings.dev_merchant_a_id,
            reference=reference,
            amount=15000,
            currency="EGP",
            description="Page row",
            idempotency_key=idempotency_key,
            request_sha256=_DIGEST,
            created_at=created_at,
            updated_at=created_at,
            link_id=link_id,
        )
        await session.commit()


async def test_list_orders_by_created_at_desc_then_id_desc(client) -> None:
    older = datetime(2026, 1, 2, 12, 0, tzinfo=UTC)
    newer = datetime(2026, 1, 3, 12, 0, tzinfo=UTC)
    id_low = UUID("00000000-0000-4000-8000-000000000001")
    id_high = UUID("00000000-0000-4000-8000-000000000002")
    id_newest = UUID("00000000-0000-4000-8000-000000000003")
    await _insert(
        link_id=id_low,
        reference="ref-page-low",
        idempotency_key="idem-page-low",
        created_at=older,
    )
    await _insert(
        link_id=id_high,
        reference="ref-page-high",
        idempotency_key="idem-page-high",
        created_at=older,
    )
    await _insert(
        link_id=id_newest,
        reference="ref-page-new",
        idempotency_key="idem-page-new",
        created_at=newer,
    )
    headers = merchant_headers("a")
    first = await client.get("/payment-links", headers=headers, params={"limit": 2})
    assert first.status_code == 200
    page = first.json()
    assert [item["id"] for item in page["items"]] == [str(id_newest), str(id_high)]
    assert page["has_more"] is True
    assert page["next_cursor"]
    assert "total_count" not in page
    second = await client.get(
        "/payment-links",
        headers=headers,
        params={"limit": 2, "cursor": page["next_cursor"]},
    )
    assert second.status_code == 200
    rest = second.json()
    assert [item["id"] for item in rest["items"]] == [str(id_low)]
    assert rest["has_more"] is False
    assert rest["next_cursor"] is None
    assert "total_count" not in rest


async def test_list_filters_status(client) -> None:
    settings = get_settings()
    moment = datetime(2026, 2, 1, 12, 0, tzinfo=UTC)
    paid_id = UUID("00000000-0000-4000-8000-000000000021")
    pending_id = UUID("00000000-0000-4000-8000-000000000022")
    await _insert(
        link_id=paid_id,
        reference="ref-filter-paid",
        idempotency_key="idem-filter-paid",
        created_at=moment,
    )
    await _insert(
        link_id=pending_id,
        reference="ref-filter-pending",
        idempotency_key="idem-filter-pending",
        created_at=moment,
    )
    await set_link_status(paid_id, settings.dev_merchant_a_id, PaymentLinkStatus.PAID)
    response = await client.get(
        "/payment-links",
        headers=merchant_headers("a"),
        params={"status": "paid"},
    )
    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [str(paid_id)]


async def test_bad_cursor_is_422(client) -> None:
    response = await client.get(
        "/payment-links",
        headers=merchant_headers("a"),
        params={"cursor": "%%%"},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_cursor"


async def test_limit_zero_is_422(client) -> None:
    response = await client.get(
        "/payment-links",
        headers=merchant_headers("a"),
        params={"limit": 0},
    )
    assert response.status_code == 422


async def test_limit_101_is_422(client) -> None:
    response = await client.get(
        "/payment-links",
        headers=merchant_headers("a"),
        params={"limit": 101},
    )
    assert response.status_code == 422
