from datetime import UTC, datetime
from uuid import UUID

import pytest

from app.models.payment_link import PaymentLink, PaymentLinkStatus
from app.models.provider_event import EventOutcome
from app.services.state import NotCancellable, apply_provider_event, cancel_or_refuse

NOW = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
PAST = datetime(2020, 1, 1, tzinfo=UTC)
FUTURE = datetime(2027, 1, 1, tzinfo=UTC)


def _link(
    status: PaymentLinkStatus,
    expires_at: datetime | None,
) -> PaymentLink:
    return PaymentLink(
        id=UUID("00000000-0000-4000-8000-000000000010"),
        merchant_id=UUID("11111111-1111-4111-8111-111111111111"),
        reference="ref-state",
        amount=15000,
        currency="EGP",
        description="state",
        status=status,
        expires_at=expires_at,
        idempotency_key="idem-state",
        request_sha256="a" * 64,
        created_at=NOW,
        updated_at=NOW,
    )


def test_pending_not_due_becomes_cancelled() -> None:
    link = _link(PaymentLinkStatus.PENDING, FUTURE)
    cancel_or_refuse(link, NOW)
    assert link.status is PaymentLinkStatus.CANCELLED


def test_pending_without_expiry_becomes_cancelled() -> None:
    link = _link(PaymentLinkStatus.PENDING, None)
    cancel_or_refuse(link, NOW)
    assert link.status is PaymentLinkStatus.CANCELLED


def test_pending_due_becomes_expired_and_refuses() -> None:
    link = _link(PaymentLinkStatus.PENDING, PAST)
    with pytest.raises(NotCancellable) as caught:
        cancel_or_refuse(link, NOW)
    assert link.status is PaymentLinkStatus.EXPIRED
    assert caught.value.status is PaymentLinkStatus.EXPIRED


def test_pending_due_at_exact_now_expires() -> None:
    link = _link(PaymentLinkStatus.PENDING, NOW)
    with pytest.raises(NotCancellable) as caught:
        cancel_or_refuse(link, NOW)
    assert link.status is PaymentLinkStatus.EXPIRED
    assert caught.value.status is PaymentLinkStatus.EXPIRED


def test_paid_with_past_expiry_stays_paid() -> None:
    link = _link(PaymentLinkStatus.PAID, PAST)
    with pytest.raises(NotCancellable) as caught:
        cancel_or_refuse(link, NOW)
    assert link.status is PaymentLinkStatus.PAID
    assert caught.value.status is PaymentLinkStatus.PAID


@pytest.mark.parametrize(
    "status",
    [
        PaymentLinkStatus.PAID,
        PaymentLinkStatus.FAILED,
        PaymentLinkStatus.CANCELLED,
        PaymentLinkStatus.EXPIRED,
    ],
)
def test_non_pending_cancel_keeps_status(status: PaymentLinkStatus) -> None:
    link = _link(status, None)
    with pytest.raises(NotCancellable) as caught:
        cancel_or_refuse(link, NOW)
    assert link.status is status
    assert caught.value.status is status


def test_pending_success_becomes_paid() -> None:
    link = _link(PaymentLinkStatus.PENDING, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.succeeded",
        amount=15000,
        now=NOW,
    )
    assert outcome is EventOutcome.APPLIED
    assert link.status is PaymentLinkStatus.PAID


def test_pending_failure_becomes_failed() -> None:
    link = _link(PaymentLinkStatus.PENDING, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.failed",
        amount=15000,
        now=NOW,
    )
    assert outcome is EventOutcome.APPLIED
    assert link.status is PaymentLinkStatus.FAILED


def test_failed_then_success_becomes_paid() -> None:
    link = _link(PaymentLinkStatus.FAILED, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.succeeded",
        amount=15000,
        now=NOW,
    )
    assert outcome is EventOutcome.APPLIED
    assert link.status is PaymentLinkStatus.PAID


def test_second_failure_stays_failed() -> None:
    link = _link(PaymentLinkStatus.FAILED, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.failed",
        amount=15000,
        now=NOW,
    )
    assert outcome is EventOutcome.IGNORED_TERMINAL
    assert link.status is PaymentLinkStatus.FAILED


def test_paid_ignores_failure() -> None:
    link = _link(PaymentLinkStatus.PAID, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.failed",
        amount=15000,
        now=PAST,
    )
    assert link.status is PaymentLinkStatus.PAID
    assert outcome is EventOutcome.IGNORED_TERMINAL


def test_paid_ignores_success() -> None:
    link = _link(PaymentLinkStatus.PAID, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.succeeded",
        amount=15000,
        now=NOW,
    )
    assert link.status is PaymentLinkStatus.PAID
    assert outcome is EventOutcome.IGNORED_TERMINAL


def test_cancelled_ignores_success() -> None:
    link = _link(PaymentLinkStatus.CANCELLED, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.succeeded",
        amount=15000,
        now=NOW,
    )
    assert link.status is PaymentLinkStatus.CANCELLED
    assert outcome is EventOutcome.IGNORED_TERMINAL


def test_expired_ignores_success() -> None:
    link = _link(PaymentLinkStatus.EXPIRED, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.succeeded",
        amount=15000,
        now=NOW,
    )
    assert link.status is PaymentLinkStatus.EXPIRED
    assert outcome is EventOutcome.IGNORED_TERMINAL


def test_amount_mismatch_does_not_mark_paid() -> None:
    link = _link(PaymentLinkStatus.PENDING, None)
    outcome = apply_provider_event(
        link,
        event_type="payment.succeeded",
        amount=15001,
        now=NOW,
    )
    assert link.status is PaymentLinkStatus.PENDING
    assert outcome is EventOutcome.AMOUNT_MISMATCH


def test_due_pending_then_success_becomes_expired() -> None:
    link = _link(PaymentLinkStatus.PENDING, PAST)
    outcome = apply_provider_event(
        link,
        event_type="payment.succeeded",
        amount=15000,
        now=NOW,
    )
    assert outcome is EventOutcome.IGNORED_TERMINAL
    assert link.status is PaymentLinkStatus.EXPIRED


def test_due_pending_amount_mismatch_is_expired_and_flagged() -> None:
    link = _link(PaymentLinkStatus.PENDING, PAST)
    outcome = apply_provider_event(
        link,
        event_type="payment.succeeded",
        amount=1,
        now=NOW,
    )
    assert link.status is PaymentLinkStatus.EXPIRED
    assert outcome is EventOutcome.AMOUNT_MISMATCH
