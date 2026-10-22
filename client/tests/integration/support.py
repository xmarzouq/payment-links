import hashlib
import hmac
import json
import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from uuid import UUID

from alembic.config import Config
from httpx import AsyncClient, Response
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from alembic import command
from app.core.config import get_settings
from app.db.seed import seed_dev_merchants
from app.db.session import (
    close_database,
    create_redis_client,
    get_session_factory,
    open_database,
)
from app.models.merchant import Merchant
from app.models.payment_link import PaymentLink, PaymentLinkStatus
from app.models.provider_event import EventOutcome, ProviderEvent

ROOT = Path(__file__).resolve().parents[2]


def upgrade_app_database() -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    command.upgrade(cfg, "head")


async def seed_dev_merchants_for_tests() -> None:
    previous = os.environ.get("APP_ENV")
    os.environ["APP_ENV"] = "dev"
    get_settings.cache_clear()
    open_database()
    try:
        await seed_dev_merchants()
    finally:
        await close_database()
        if previous is None:
            os.environ.pop("APP_ENV", None)
        else:
            os.environ["APP_ENV"] = previous
        get_settings.cache_clear()


async def prepare_merchant_api() -> None:
    await seed_dev_merchants_for_tests()
    await clear_rate_limit_keys()
    await delete_payment_links()


async def delete_payment_links() -> None:
    open_database()
    try:
        factory = get_session_factory()
        async with factory() as session:
            await session.execute(delete(ProviderEvent))
            await session.execute(delete(PaymentLink))
            await session.commit()
    finally:
        await close_database()


@asynccontextmanager
async def session_scope() -> AsyncGenerator[AsyncSession, None]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


@dataclass(frozen=True)
class StoredLink:
    id: UUID
    merchant_id: UUID
    reference: str
    amount: int
    status: str
    idempotency_key: str
    request_sha256: str


@dataclass(frozen=True)
class StoredMerchant:
    merchant_id: UUID
    display_name: str
    key_id: UUID


async def count_links(*, idempotency_key: str | None = None) -> int:
    async with session_scope() as session:
        stmt = select(func.count()).select_from(PaymentLink)
        if idempotency_key is not None:
            stmt = stmt.where(PaymentLink.idempotency_key == idempotency_key)
        counted = await session.scalar(stmt)
    return int(counted or 0)


async def load_link(link_id: UUID) -> StoredLink | None:
    async with session_scope() as session:
        row = await session.get(PaymentLink, link_id)
        if row is None:
            return None
        return StoredLink(
            id=row.id,
            merchant_id=row.merchant_id,
            reference=row.reference,
            amount=row.amount,
            status=row.status.value,
            idempotency_key=row.idempotency_key,
            request_sha256=row.request_sha256,
        )


async def load_merchant(merchant_id: UUID) -> StoredMerchant | None:
    async with session_scope() as session:
        row = await session.get(Merchant, merchant_id)
        if row is None:
            return None
        return StoredMerchant(
            merchant_id=row.id,
            display_name=row.display_name,
            key_id=row.api_key_id,
        )


async def set_link_status(
    link_id: UUID,
    merchant_id: UUID,
    status: PaymentLinkStatus,
) -> None:
    async with session_scope() as session:
        await session.execute(
            update(PaymentLink)
            .where(
                PaymentLink.id == link_id,
                PaymentLink.merchant_id == merchant_id,
            )
            .values(status=status)
        )
        await session.commit()


def merchant_headers(
    merchant: str,
    idempotency_key: str | None = None,
) -> dict[str, str]:
    key_name = "DEV_MERCHANT_A_API_KEY" if merchant == "a" else "DEV_MERCHANT_B_API_KEY"
    headers = {"X-API-Key": os.environ[key_name]}
    if idempotency_key is not None:
        headers["Idempotency-Key"] = idempotency_key
    return headers


def link_payload(
    reference: str,
    *,
    amount: int = 15000,
    currency: str = "EGP",
    description: str = "Create link",
    expires_at: str | None = None,
    extra: dict[str, object] | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "reference": reference,
        "amount": amount,
        "currency": currency,
        "description": description,
    }
    if expires_at is not None:
        payload["expires_at"] = expires_at
    if extra is not None:
        payload.update(extra)
    return payload


async def post_link(
    client: AsyncClient,
    merchant: str,
    idempotency_key: str,
    reference: str,
    *,
    amount: int = 15000,
    currency: str = "EGP",
    description: str = "Create link",
    expires_at: str | None = None,
    extra: dict[str, object] | None = None,
) -> Response:
    return await client.post(
        "/payment-links",
        headers=merchant_headers(merchant, idempotency_key),
        json=link_payload(
            reference,
            amount=amount,
            currency=currency,
            description=description,
            expires_at=expires_at,
            extra=extra,
        ),
    )


@dataclass(frozen=True)
class StoredEvent:
    event_id: str
    payload_sha256: str
    provider_payment_link_id: str
    payment_link_id: UUID | None
    event_type: str
    amount: int
    occurred_at: datetime
    outcome: str


def webhook_bytes(payload: dict[str, object]) -> bytes:
    return json.dumps(payload, separators=(",", ":")).encode()


def sign_webhook(body: bytes) -> str:
    secret = os.environ["WEBHOOK_HMAC_SECRET"].encode()
    return hmac.new(secret, body, hashlib.sha256).hexdigest()


def signed_headers(body: bytes) -> dict[str, str]:
    return {
        "Content-Type": "application/json",
        "X-Signature": sign_webhook(body),
    }


def event_body(
    payment_link_id: str,
    *,
    event_id: str,
    event_type: str = "payment.succeeded",
    amount: int = 15000,
    occurred_at: str = "2026-10-22T12:00:00Z",
) -> bytes:
    return webhook_bytes(
        {
            "event_id": event_id,
            "type": event_type,
            "payment_link_id": payment_link_id,
            "amount": amount,
            "occurred_at": occurred_at,
        }
    )


async def post_webhook(
    client: AsyncClient,
    body: bytes,
    headers: dict[str, str] | None = None,
) -> Response:
    return await client.post("/webhooks/provider", content=body, headers=headers)


async def count_events() -> int:
    async with session_scope() as session:
        counted = await session.scalar(select(func.count()).select_from(ProviderEvent))
    return int(counted or 0)


async def load_event(event_id: str) -> StoredEvent | None:
    async with session_scope() as session:
        row = await session.scalar(
            select(ProviderEvent).where(ProviderEvent.event_id == event_id)
        )
        if row is None:
            return None
        outcome = row.outcome
        outcome_text = (
            outcome.value if isinstance(outcome, EventOutcome) else str(outcome)
        )
        return StoredEvent(
            event_id=row.event_id,
            payload_sha256=row.payload_sha256,
            provider_payment_link_id=row.provider_payment_link_id,
            payment_link_id=row.payment_link_id,
            event_type=row.event_type,
            amount=row.amount,
            occurred_at=row.occurred_at,
            outcome=outcome_text,
        )


async def clear_rate_limit_keys() -> None:
    client = create_redis_client(os.environ["REDIS_URL"])
    try:
        keys = await client.keys("rl:v1:*")
        if keys:
            await client.delete(*keys)
    finally:
        await client.aclose()
