import hashlib
from dataclasses import dataclass
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repos.payment_links import PaymentLinkRepository
from app.db.repos.provider_events import ProviderEventRepository
from app.models.provider_event import EventOutcome, ProviderEvent
from app.schemas.webhook import WebhookPayload, WebhookResponse
from app.services.clock import utcnow
from app.services.payment_links import constraint_name
from app.services.state import apply_provider_event

_EVENT_ID_UNIQUE = "uq_provider_events_event_id"


@dataclass(frozen=True)
class WebhookResult:
    response: WebhookResponse


def payload_mismatch(event_id: str) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "payload_mismatch",
            "message": "Event id was used with a different payload",
            "event_id": event_id,
        },
    )


def database_error() -> HTTPException:
    return HTTPException(
        status_code=500,
        detail={
            "code": "database_error",
            "message": "Database operation failed",
        },
    )


def _parse_link_id(value: str) -> UUID | None:
    try:
        return UUID(value)
    except ValueError:
        return None


class WebhookService:
    def __init__(
        self,
        events: ProviderEventRepository | None = None,
        links: PaymentLinkRepository | None = None,
    ) -> None:
        self._events = events or ProviderEventRepository()
        self._links = links or PaymentLinkRepository()

    async def handle(
        self,
        session: AsyncSession,
        *,
        body: bytes,
        payload: WebhookPayload,
    ) -> WebhookResult:
        digest = hashlib.sha256(body).hexdigest()
        event = ProviderEvent(
            id=uuid4(),
            event_id=payload.event_id,
            payload_sha256=digest,
            provider_payment_link_id=payload.payment_link_id,
            payment_link_id=None,
            event_type=payload.type,
            amount=payload.amount,
            occurred_at=payload.occurred_at,
            outcome=EventOutcome.UNKNOWN_LINK,
            payload=payload.model_dump(mode="json"),
        )
        try:
            self._events.add(session, event)
            await self._events.flush(session)
        except IntegrityError as exc:
            return await self._replay_or_conflict(session, exc, payload, digest)
        await self._finish(session, event, payload)
        return WebhookResult(
            response=WebhookResponse(
                event_id=payload.event_id,
                outcome=event.outcome,
                duplicate=False,
            )
        )

    async def _replay_or_conflict(
        self,
        session: AsyncSession,
        exc: IntegrityError,
        payload: WebhookPayload,
        digest: str,
    ) -> WebhookResult:
        await session.rollback()
        if constraint_name(exc) != _EVENT_ID_UNIQUE:
            raise exc
        stored = await self._events.get_by_event_id(
            session,
            event_id=payload.event_id,
        )
        if stored is None:
            raise database_error() from exc
        if stored.payload_sha256 == digest:
            return WebhookResult(
                response=WebhookResponse(
                    event_id=stored.event_id,
                    outcome=stored.outcome,
                    duplicate=True,
                )
            )
        raise payload_mismatch(payload.event_id) from exc

    async def _finish(
        self,
        session: AsyncSession,
        event: ProviderEvent,
        payload: WebhookPayload,
    ) -> None:
        link_id = _parse_link_id(payload.payment_link_id)
        if link_id is None:
            event.outcome = EventOutcome.UNKNOWN_LINK
            await session.commit()
            return
        link = await self._links.get_for_update_by_id(session, link_id=link_id)
        if link is None:
            event.outcome = EventOutcome.UNKNOWN_LINK
            await session.commit()
            return
        now = utcnow()
        previous = link.status
        outcome = apply_provider_event(
            link,
            event_type=payload.type,
            amount=payload.amount,
            now=now,
        )
        event.payment_link_id = link.id
        event.outcome = outcome
        if link.status != previous:
            link.updated_at = now
        await session.commit()
