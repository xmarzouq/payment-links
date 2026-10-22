from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from support import (
    count_events,
    event_body,
    load_event,
    load_link,
    merchant_headers,
    post_link,
    post_webhook,
    prepare_merchant_api,
    session_scope,
    signed_headers,
    upgrade_app_database,
    webhook_bytes,
)

from app.core.config import get_settings
from app.db.repos.payment_links import PaymentLinkRepository
from app.main import create_app


@pytest.fixture(scope="module", autouse=True)
def _schema() -> None:
    upgrade_app_database()


@pytest.fixture(autouse=True)
async def _ready() -> None:
    await prepare_merchant_api()


async def _create(
    client: AsyncClient, key: str, reference: str, **kwargs: object
) -> str:
    created = await post_link(client, "a", key, reference, **kwargs)
    assert created.status_code == 201
    return str(created.json()["id"])


async def test_missing_signature_is_401_and_writes_nothing(client) -> None:
    before = await count_events()
    body = event_body(str(uuid4()), event_id="evt-missing-sig")
    response = await post_webhook(
        client,
        body,
        {"Content-Type": "application/json"},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_signature"
    assert await count_events() == before


async def test_bad_signature_is_401_and_writes_nothing(client) -> None:
    before = await count_events()
    body = event_body(str(uuid4()), event_id="evt-bad-sig")
    response = await post_webhook(
        client,
        body,
        {"Content-Type": "application/json", "X-Signature": "ab" * 32},
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "invalid_signature"
    assert await count_events() == before


async def test_valid_signature_bad_json_is_422_and_writes_nothing(client) -> None:
    before = await count_events()
    body = b"{"
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_payload"
    assert await count_events() == before


async def test_valid_signature_unknown_field_is_422(client) -> None:
    before = await count_events()
    body = webhook_bytes(
        {
            "event_id": "evt-unknown-field",
            "type": "payment.succeeded",
            "payment_link_id": str(uuid4()),
            "amount": 15000,
            "occurred_at": "2026-10-22T12:00:00Z",
            "extra": "no",
        }
    )
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "invalid_payload"
    assert await count_events() == before


async def test_success_marks_pending_paid(client) -> None:
    link_id = await _create(client, "idem-wh-paid", "ref-wh-paid")
    occurred_at = "2026-10-22T12:00:00Z"
    body = event_body(link_id, event_id="evt-paid", occurred_at=occurred_at)
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 200
    payload = response.json()
    assert payload["event_id"] == "evt-paid"
    assert payload["outcome"] == "applied"
    assert payload["duplicate"] is False
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "paid"
    assert await count_events() == 1
    event = await load_event("evt-paid")
    assert event is not None
    assert event.occurred_at == datetime(2026, 10, 22, 12, 0, tzinfo=UTC)
    assert event.payment_link_id == UUID(link_id)
    assert event.provider_payment_link_id == link_id
    assert event.outcome == "applied"


async def test_duplicate_event_same_bytes_is_200(client) -> None:
    link_id = await _create(client, "idem-wh-dup", "ref-wh-dup")
    body = event_body(link_id, event_id="evt-dup")
    headers = signed_headers(body)
    first = await post_webhook(client, body, headers)
    second = await post_webhook(client, body, headers)
    assert first.status_code == 200
    assert first.json()["duplicate"] is False
    assert second.status_code == 200
    assert second.json()["duplicate"] is True
    assert second.json()["outcome"] == "applied"
    assert await count_events() == 1
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "paid"


async def test_duplicate_event_different_bytes_is_409(client) -> None:
    link_id = await _create(client, "idem-wh-body", "ref-wh-body")
    first_body = event_body(link_id, event_id="evt-body", amount=15000)
    second_body = event_body(link_id, event_id="evt-body", amount=15001)
    first = await post_webhook(client, first_body, signed_headers(first_body))
    second = await post_webhook(client, second_body, signed_headers(second_body))
    assert first.status_code == 200
    assert second.status_code == 409
    detail = second.json()["detail"]
    assert detail["code"] == "payload_mismatch"
    assert detail["event_id"] == "evt-body"
    assert await count_events() == 1
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "paid"
    assert stored.amount == 15000


async def test_amount_mismatch_stays_pending(client) -> None:
    link_id = await _create(client, "idem-wh-amount", "ref-wh-amount")
    body = event_body(link_id, event_id="evt-amount", amount=15001)
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 200
    assert response.json()["outcome"] == "amount_mismatch"
    assert response.json()["duplicate"] is False
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "pending"
    event = await load_event("evt-amount")
    assert event is not None
    assert event.outcome == "amount_mismatch"
    assert event.payment_link_id == UUID(link_id)


async def test_unknown_link_stores_null_fk(client) -> None:
    body = event_body("not-a-uuid", event_id="evt-not-uuid")
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 200
    assert response.json()["outcome"] == "unknown_link"
    event = await load_event("evt-not-uuid")
    assert event is not None
    assert event.payment_link_id is None
    assert event.provider_payment_link_id == "not-a-uuid"
    assert event.outcome == "unknown_link"


async def test_unknown_uuid_stores_null_fk(client) -> None:
    missing = "99999999-9999-4999-8999-999999999999"
    body = event_body(missing, event_id="evt-missing-uuid")
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 200
    assert response.json()["outcome"] == "unknown_link"
    event = await load_event("evt-missing-uuid")
    assert event is not None
    assert event.payment_link_id is None
    assert event.provider_payment_link_id == missing
    assert event.outcome == "unknown_link"


async def test_failed_then_success(client) -> None:
    link_id = await _create(client, "idem-wh-fail-then", "ref-wh-fail-then")
    failure = event_body(
        link_id,
        event_id="evt-fail-1",
        event_type="payment.failed",
    )
    success = event_body(
        link_id,
        event_id="evt-fail-2",
        event_type="payment.succeeded",
    )
    first = await post_webhook(client, failure, signed_headers(failure))
    second = await post_webhook(client, success, signed_headers(success))
    assert first.status_code == 200
    assert first.json()["outcome"] == "applied"
    assert second.status_code == 200
    assert second.json()["outcome"] == "applied"
    assert await count_events() == 2
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "paid"


async def test_success_then_failure(client) -> None:
    link_id = await _create(client, "idem-wh-paid-then", "ref-wh-paid-then")
    success = event_body(link_id, event_id="evt-paid-1")
    failure = event_body(
        link_id,
        event_id="evt-paid-2",
        event_type="payment.failed",
    )
    await post_webhook(client, success, signed_headers(success))
    second = await post_webhook(client, failure, signed_headers(failure))
    assert second.status_code == 200
    assert second.json()["outcome"] == "ignored_terminal"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "paid"


async def test_success_after_cancel(client) -> None:
    link_id = await _create(client, "idem-wh-cancel", "ref-wh-cancel")
    cancelled = await client.post(
        f"/payment-links/{link_id}/cancel",
        headers=merchant_headers("a"),
    )
    assert cancelled.status_code == 200
    body = event_body(link_id, event_id="evt-after-cancel")
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 200
    assert response.json()["outcome"] == "ignored_terminal"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "cancelled"


async def test_success_after_expiry(client) -> None:
    link_id = await _create(
        client,
        "idem-wh-expired",
        "ref-wh-expired",
        expires_at="2020-01-01T00:00:00Z",
    )
    body = event_body(link_id, event_id="evt-after-expiry")
    response = await post_webhook(client, body, signed_headers(body))
    assert response.status_code == 200
    assert response.json()["outcome"] == "ignored_terminal"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "expired"


async def test_out_of_order_occurred_at_does_not_regress_paid(client) -> None:
    link_id = await _create(client, "idem-wh-order", "ref-wh-order")
    success = event_body(
        link_id,
        event_id="evt-order-success",
        occurred_at="2026-10-20T12:00:00Z",
    )
    failure = event_body(
        link_id,
        event_id="evt-order-failure",
        event_type="payment.failed",
        occurred_at="2026-10-20T09:00:00Z",
    )
    first = await post_webhook(client, success, signed_headers(success))
    second = await post_webhook(client, failure, signed_headers(failure))
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["outcome"] == "ignored_terminal"
    stored = await load_link(UUID(link_id))
    assert stored is not None
    assert stored.status == "paid"
    failure_event = await load_event("evt-order-failure")
    assert failure_event is not None
    assert failure_event.occurred_at == datetime(2026, 10, 20, 9, 0, tzinfo=UTC)


async def test_body_over_65536_is_413(client) -> None:
    before = await count_events()
    response = await client.post("/webhooks/provider", content=b"x" * 65537)
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "body_too_large"
    assert await count_events() == before


async def test_webhook_succeeds_while_redis_down(monkeypatch) -> None:
    repository = PaymentLinkRepository()
    async with session_scope() as session:
        link = await repository.insert_new(
            session,
            merchant_id=get_settings().dev_merchant_a_id,
            reference="ref-wh-redis",
            amount=15000,
            currency="EGP",
            description="Webhook while Redis is down",
            idempotency_key="idem-wh-redis",
            request_sha256="d" * 64,
        )
        await session.commit()
        link_id = str(link.id)
    monkeypatch.setenv("REDIS_URL", "redis://127.0.0.1:6399/1")
    get_settings.cache_clear()
    application = create_app()
    body = event_body(link_id, event_id="evt-redis-down")
    async with application.router.lifespan_context(application):
        transport = ASGITransport(app=application)
        async with AsyncClient(transport=transport, base_url="http://test") as http:
            response = await post_webhook(http, body, signed_headers(body))
        stored = await load_link(UUID(link_id))
    assert response.status_code == 200
    assert response.json()["outcome"] == "applied"
    assert stored is not None
    assert stored.status == "paid"


async def _install_fail_trigger() -> None:
    async with session_scope() as session:
        await session.execute(
            text("DROP TRIGGER IF EXISTS provider_events_fail_ins ON provider_events")
        )
        await session.execute(text("DROP FUNCTION IF EXISTS provider_events_fail()"))
        await session.execute(
            text(
                """
                CREATE FUNCTION provider_events_fail() RETURNS trigger
                LANGUAGE plpgsql AS $$
                BEGIN
                    RAISE EXCEPTION 'forced webhook failure';
                END;
                $$
                """
            )
        )
        await session.execute(
            text(
                """
                CREATE TRIGGER provider_events_fail_ins
                BEFORE INSERT ON provider_events
                FOR EACH ROW
                EXECUTE FUNCTION provider_events_fail()
                """
            )
        )
        await session.commit()


async def _drop_fail_trigger() -> None:
    async with session_scope() as session:
        await session.execute(
            text("DROP TRIGGER IF EXISTS provider_events_fail_ins ON provider_events")
        )
        await session.execute(text("DROP FUNCTION IF EXISTS provider_events_fail()"))
        await session.commit()


async def test_webhook_db_failure_rolls_back_and_returns_500(client) -> None:
    link_id = await _create(client, "idem-wh-db", "ref-wh-db")
    await _install_fail_trigger()
    try:
        body = event_body(link_id, event_id="evt-db-fail")
        response = await post_webhook(client, body, signed_headers(body))
        assert response.status_code == 500
        assert response.json()["detail"]["code"] == "database_error"
        assert await count_events() == 0
        stored = await load_link(UUID(link_id))
        assert stored is not None
        assert stored.status == "pending"
    finally:
        await _drop_fail_trigger()
