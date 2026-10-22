import base64
import binascii
import json
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repos.payment_links import PaymentLinkRepository
from app.models.payment_link import PaymentLink, PaymentLinkStatus
from app.schemas.merchant import MerchantClaims
from app.schemas.payment_link import PaymentLinkCreate, PaymentLinkListQuery
from app.services.clock import utcnow
from app.services.state import NotCancellable, cancel_or_refuse
from app.utils.hashing import canonical_create_sha256

_REFERENCE_UNIQUE = "uq_payment_links_merchant_reference"
_CURSOR_TIME = "%Y-%m-%dT%H:%M:%S.%fZ"


def constraint_name(exc: BaseException) -> str | None:
    pending: list[BaseException] = [exc]
    seen: set[int] = set()
    while pending:
        current = pending.pop()
        marker = id(current)
        if marker in seen:
            continue
        seen.add(marker)
        name = getattr(current, "constraint_name", None)
        if isinstance(name, str):
            return name
        cause = current.__cause__
        if isinstance(cause, BaseException):
            pending.append(cause)
        orig = getattr(current, "orig", None)
        if isinstance(orig, BaseException):
            pending.append(orig)
    return None


def reference_conflict() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "reference_conflict",
            "message": "Reference already exists for this merchant",
        },
    )


def idempotency_conflict() -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "idempotency_conflict",
            "message": "Idempotency-Key was used with a different payload",
        },
    )


def idempotency_lookup_failed() -> HTTPException:
    return HTTPException(
        status_code=500,
        detail={
            "code": "idempotency_lookup_failed",
            "message": "Idempotency row missing after conflict",
        },
    )


def not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "not_found", "message": "Payment link not found"},
    )


def not_cancellable(status: PaymentLinkStatus) -> HTTPException:
    return HTTPException(
        status_code=409,
        detail={
            "code": "not_cancellable",
            "message": "Only a pending link can be cancelled",
            "status": status.value,
        },
    )


def invalid_cursor() -> HTTPException:
    return HTTPException(
        status_code=422,
        detail={"code": "invalid_cursor", "message": "Cursor is invalid"},
    )


def encode_cursor(created_at: datetime, link_id: UUID) -> str:
    raw = json.dumps(
        {
            "created_at": created_at.astimezone(UTC).strftime(_CURSOR_TIME),
            "id": str(link_id),
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    return base64.urlsafe_b64encode(raw).decode()


def decode_cursor(value: str) -> tuple[datetime, UUID]:
    try:
        return _parse_cursor(value)
    except (
        ValueError,
        KeyError,
        TypeError,
        json.JSONDecodeError,
        binascii.Error,
        UnicodeError,
    ):
        raise invalid_cursor() from None


def _parse_cursor(value: str) -> tuple[datetime, UUID]:
    padded = value + "=" * (-len(value) % 4)
    payload = json.loads(base64.urlsafe_b64decode(padded))
    if not isinstance(payload, dict):
        raise TypeError
    created_raw = payload["created_at"]
    identity = payload["id"]
    if not isinstance(created_raw, str) or not isinstance(identity, str):
        raise TypeError
    created_at = datetime.strptime(created_raw, _CURSOR_TIME).replace(tzinfo=UTC)
    return created_at, UUID(identity)


class PaymentLinkService:
    def __init__(self, repository: PaymentLinkRepository | None = None) -> None:
        self._repository = repository or PaymentLinkRepository()

    async def create(
        self,
        session: AsyncSession,
        claims: MerchantClaims,
        body: PaymentLinkCreate,
        idempotency_key: str,
    ) -> tuple[PaymentLink, bool]:
        digest = canonical_create_sha256(body)
        try:
            inserted = await self._repository.insert_on_idempotency_conflict_do_nothing(
                session,
                merchant_id=claims.merchant_id,
                reference=body.reference,
                amount=body.amount,
                currency=body.currency,
                description=body.description,
                expires_at=body.expires_at,
                idempotency_key=idempotency_key,
                request_sha256=digest,
            )
        except IntegrityError as exc:
            await session.rollback()
            if constraint_name(exc) == _REFERENCE_UNIQUE:
                raise reference_conflict() from exc
            raise
        if inserted is None:
            existing = await self._repository.get_by_merchant_and_idempotency_key(
                session,
                merchant_id=claims.merchant_id,
                idempotency_key=idempotency_key,
            )
            if existing is None:
                raise idempotency_lookup_failed()
            if existing.request_sha256 == digest:
                return existing, False
            raise idempotency_conflict()
        await session.commit()
        return inserted, True

    async def get(
        self,
        session: AsyncSession,
        claims: MerchantClaims,
        link_id: UUID,
    ) -> PaymentLink:
        row = await self._repository.get_by_merchant_and_id(
            session,
            merchant_id=claims.merchant_id,
            link_id=link_id,
        )
        if row is None:
            raise not_found()
        return row

    async def list_links(
        self,
        session: AsyncSession,
        claims: MerchantClaims,
        query: PaymentLinkListQuery,
    ) -> tuple[list[PaymentLink], str | None, bool]:
        cursor = None
        if query.cursor is not None:
            cursor = decode_cursor(query.cursor)
        rows = await self._repository.list_for_merchant(
            session,
            merchant_id=claims.merchant_id,
            limit=query.limit,
            status=query.status,
            cursor=cursor,
        )
        has_more = len(rows) > query.limit
        page = rows[: query.limit]
        next_cursor = None
        if has_more:
            last = page[-1]
            next_cursor = encode_cursor(last.created_at, last.id)
        return page, next_cursor, has_more

    async def cancel(
        self,
        session: AsyncSession,
        claims: MerchantClaims,
        link_id: UUID,
    ) -> PaymentLink:
        link = await self._repository.get_for_update_by_merchant_and_id(
            session,
            merchant_id=claims.merchant_id,
            link_id=link_id,
        )
        if link is None:
            raise not_found()
        now = utcnow()
        previous_status = link.status
        try:
            cancel_or_refuse(link, now)
        except NotCancellable as exc:
            if link.status != previous_status:
                link.updated_at = now
                await session.commit()
            raise not_cancellable(exc.status) from exc
        link.updated_at = now
        await session.commit()
        return link
