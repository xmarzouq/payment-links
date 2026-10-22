from datetime import datetime

from app.models.payment_link import PaymentLink, PaymentLinkStatus
from app.models.provider_event import EventOutcome


class NotCancellable(Exception):
    def __init__(self, status: PaymentLinkStatus) -> None:
        self.status = status


def expire_if_due(link: PaymentLink, now: datetime) -> bool:
    if (
        link.status == PaymentLinkStatus.PENDING
        and link.expires_at is not None
        and link.expires_at <= now
    ):
        link.status = PaymentLinkStatus.EXPIRED
        return True
    return False


def cancel_or_refuse(link: PaymentLink, now: datetime) -> None:
    expire_if_due(link, now)
    if link.status != PaymentLinkStatus.PENDING:
        raise NotCancellable(link.status)
    link.status = PaymentLinkStatus.CANCELLED


def apply_provider_event(
    link: PaymentLink,
    *,
    event_type: str,
    amount: int,
    now: datetime,
) -> EventOutcome:
    expire_if_due(link, now)
    if amount != link.amount:
        return EventOutcome.AMOUNT_MISMATCH
    if link.status in {
        PaymentLinkStatus.PAID,
        PaymentLinkStatus.CANCELLED,
        PaymentLinkStatus.EXPIRED,
    }:
        return EventOutcome.IGNORED_TERMINAL
    if link.status == PaymentLinkStatus.FAILED:
        if event_type == "payment.succeeded":
            link.status = PaymentLinkStatus.PAID
            return EventOutcome.APPLIED
        return EventOutcome.IGNORED_TERMINAL
    if event_type == "payment.succeeded":
        link.status = PaymentLinkStatus.PAID
    elif event_type == "payment.failed":
        link.status = PaymentLinkStatus.FAILED
    else:
        raise ValueError(event_type)
    return EventOutcome.APPLIED
