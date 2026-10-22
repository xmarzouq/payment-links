from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import func, literal, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repos.base import BaseRepository
from app.models.payment_link import PaymentLink, PaymentLinkStatus


class PaymentLinkRepository(BaseRepository[PaymentLink]):
    def __init__(self) -> None:
        super().__init__(PaymentLink)

    async def get_by_merchant_and_id(
        self,
        session: AsyncSession,
        *,
        merchant_id: UUID,
        link_id: UUID,
    ) -> PaymentLink | None:
        stmt = select(PaymentLink).where(
            PaymentLink.id == link_id,
            PaymentLink.merchant_id == merchant_id,
        )
        return await session.scalar(stmt)

    async def get_for_update_by_merchant_and_id(
        self,
        session: AsyncSession,
        *,
        merchant_id: UUID,
        link_id: UUID,
    ) -> PaymentLink | None:
        stmt = (
            select(PaymentLink)
            .where(
                PaymentLink.id == link_id,
                PaymentLink.merchant_id == merchant_id,
            )
            .with_for_update()
        )
        return await session.scalar(stmt)

    async def get_for_update_by_id(
        self,
        session: AsyncSession,
        *,
        link_id: UUID,
    ) -> PaymentLink | None:
        """Lock one link by primary key; the webhook has no merchant to filter."""
        stmt = select(PaymentLink).where(PaymentLink.id == link_id).with_for_update()
        return await session.scalar(stmt)

    async def get_by_merchant_and_idempotency_key(
        self,
        session: AsyncSession,
        *,
        merchant_id: UUID,
        idempotency_key: str,
    ) -> PaymentLink | None:
        stmt = select(PaymentLink).where(
            PaymentLink.merchant_id == merchant_id,
            PaymentLink.idempotency_key == idempotency_key,
        )
        return await session.scalar(stmt)

    async def insert_new(
        self,
        session: AsyncSession,
        *,
        merchant_id: UUID,
        reference: str,
        amount: int,
        currency: str,
        description: str,
        idempotency_key: str,
        request_sha256: str,
        expires_at: datetime | None = None,
        created_at: datetime | None = None,
        updated_at: datetime | None = None,
        link_id: UUID | None = None,
    ) -> PaymentLink:
        row = PaymentLink(
            id=link_id or uuid4(),
            merchant_id=merchant_id,
            reference=reference,
            amount=amount,
            currency=currency,
            description=description,
            status=PaymentLinkStatus.PENDING,
            expires_at=expires_at,
            idempotency_key=idempotency_key,
            request_sha256=request_sha256,
        )
        if created_at is not None:
            row.created_at = created_at
        if updated_at is not None:
            row.updated_at = updated_at
        self.add(session, row)
        await self.flush(session)
        return row

    async def insert_on_idempotency_conflict_do_nothing(
        self,
        session: AsyncSession,
        *,
        merchant_id: UUID,
        reference: str,
        amount: int,
        currency: str,
        description: str,
        expires_at: datetime | None,
        idempotency_key: str,
        request_sha256: str,
    ) -> PaymentLink | None:
        stmt = (
            pg_insert(PaymentLink)
            .values(
                id=uuid4(),
                merchant_id=merchant_id,
                reference=reference,
                amount=amount,
                currency=currency,
                description=description,
                status=PaymentLinkStatus.PENDING,
                expires_at=expires_at,
                idempotency_key=idempotency_key,
                request_sha256=request_sha256,
                created_at=func.now(),
                updated_at=func.now(),
            )
            .on_conflict_do_nothing(
                constraint="uq_payment_links_merchant_idempotency",
            )
            .returning(PaymentLink)
        )
        result = await session.scalars(stmt)
        return result.first()

    async def list_for_merchant(
        self,
        session: AsyncSession,
        *,
        merchant_id: UUID,
        limit: int,
        status: PaymentLinkStatus | None,
        cursor: tuple[datetime, UUID] | None,
    ) -> list[PaymentLink]:
        stmt = select(PaymentLink).where(PaymentLink.merchant_id == merchant_id)
        if status is not None:
            stmt = stmt.where(PaymentLink.status == status)
        if cursor is not None:
            created_at, cursor_id = cursor
            stmt = stmt.where(
                tuple_(PaymentLink.created_at, PaymentLink.id)
                < tuple_(literal(created_at), literal(cursor_id))
            )
        stmt = stmt.order_by(
            PaymentLink.created_at.desc(),
            PaymentLink.id.desc(),
        ).limit(limit + 1)
        result = await session.scalars(stmt)
        return list(result.all())
