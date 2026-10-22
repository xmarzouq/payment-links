import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from uuid import UUID

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from support import (
    count_events,
    count_links,
    event_body,
    load_link,
    merchant_headers,
    post_link,
    post_webhook,
    prepare_merchant_api,
    session_scope,
    signed_headers,
    upgrade_app_database,
)

from app.main import create_app
from app.models.payment_link import PaymentLink, PaymentLinkStatus


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _ready() -> None:
    await prepare_merchant_api()


@asynccontextmanager
async def http_pair() -> AsyncGenerator[tuple[AsyncClient, AsyncClient], None]:
    application = create_app()
    async with (
        application.router.lifespan_context(application),
        AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://test",
            timeout=30.0,
        ) as left,
        AsyncClient(
            transport=ASGITransport(app=application),
            base_url="http://test",
            timeout=30.0,
        ) as right,
    ):
        yield left, right


async def _overlap[T](
    left: Callable[[], Awaitable[T]],
    right: Callable[[], Awaitable[T]],
) -> tuple[T, T]:
    barrier = asyncio.Barrier(2)

    async def run(call: Callable[[], Awaitable[T]]) -> T:
        await asyncio.wait_for(barrier.wait(), timeout=10)
        return await call()

    first, second = await asyncio.gather(run(left), run(right))
    return first, second


async def test_failure_after_committed_paid_stays_paid(client) -> None:
    """QA SEQ4. Sequential: paid is committed before the failure webhook starts."""
    created = await post_link(client, "a", "idem-seq4", "ref-seq4")
    assert created.status_code == 201
    link_id = UUID(created.json()["id"])
    async with session_scope() as session:
        row = await session.scalar(
            select(PaymentLink).where(PaymentLink.id == link_id).with_for_update()
        )
        assert row is not None
        row.status = PaymentLinkStatus.PAID
        await session.commit()
    body = event_body(
        str(link_id),
        event_id="evt-seq4-fail",
        event_type="payment.failed",
    )
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 200
    assert response.json()["outcome"] == "ignored_terminal"
    assert response.json()["duplicate"] is False
    stored = await load_link(link_id)
    assert stored is not None
    assert stored.status == "paid"


async def test_concurrent_create_same_key_same_body() -> None:
    async with http_pair() as (left, right):
        first, second = await _overlap(
            lambda: post_link(left, "a", "idem-conc-same", "ref-conc-same"),
            lambda: post_link(right, "a", "idem-conc-same", "ref-conc-same"),
        )
        assert {first.status_code, second.status_code} == {201, 200}
        assert first.json()["id"] == second.json()["id"]
        assert await count_links() == 1


async def test_concurrent_create_same_key_different_amount() -> None:
    async with http_pair() as (left, right):
        first, second = await _overlap(
            lambda: post_link(
                left,
                "a",
                "idem-conc-diff",
                "ref-conc-diff-a",
                amount=15000,
            ),
            lambda: post_link(
                right,
                "a",
                "idem-conc-diff",
                "ref-conc-diff-b",
                amount=16000,
            ),
        )
        assert {first.status_code, second.status_code} == {201, 409}
        winner = first if first.status_code == 201 else second
        stored = await load_link(UUID(winner.json()["id"]))
        assert stored is not None
        assert stored.amount == winner.json()["amount"]
        assert await count_links() == 1


async def test_concurrent_duplicate_webhook() -> None:
    async with http_pair() as (left, right):
        created = await post_link(left, "a", "idem-conc-dup", "ref-conc-dup")
        assert created.status_code == 201
        link_id = created.json()["id"]
        body = event_body(link_id, event_id="evt-conc-dup")
        headers = signed_headers(body)
        first, second = await _overlap(
            lambda: post_webhook(left, body, headers),
            lambda: post_webhook(right, body, headers),
        )
        assert first.status_code == 200
        assert second.status_code == 200
        assert {first.json()["duplicate"], second.json()["duplicate"]} == {False, True}
        assert await count_events() == 1
        stored = await load_link(UUID(link_id))
        assert stored is not None
        assert stored.status == "paid"


async def test_concurrent_cancel_and_success_is_one_legal_end() -> None:
    async with http_pair() as (left, right):
        created = await post_link(
            left,
            "a",
            "idem-conc-cancel",
            "ref-conc-cancel",
            expires_at="2027-06-01T00:00:00Z",
        )
        assert created.status_code == 201
        link_id = created.json()["id"]
        body = event_body(link_id, event_id="evt-conc-cancel")
        headers = signed_headers(body)

        async def cancel_call():
            return await left.post(
                f"/payment-links/{link_id}/cancel",
                headers=merchant_headers("a"),
            )

        async def webhook_call():
            return await post_webhook(right, body, headers)

        cancel_response, webhook_response = await _overlap(cancel_call, webhook_call)
        assert webhook_response.status_code == 200
        outcome = webhook_response.json()["outcome"]
        stored = await load_link(UUID(link_id))
        assert stored is not None
        status = stored.status
        paid_and_cancel_rejected = (
            status == "paid"
            and cancel_response.status_code == 409
            and outcome == "applied"
        )
        cancelled_and_ignored = (
            status == "cancelled"
            and cancel_response.status_code == 200
            and outcome == "ignored_terminal"
        )
        assert paid_and_cancel_rejected or cancelled_and_ignored
        assert not (status == "paid" and cancel_response.status_code == 200)
        assert not (status == "cancelled" and outcome == "applied")
        assert await count_events() == 1
