import enum
from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    desc,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import conv

from app.db.base import Base


class PaymentLinkStatus(str, enum.Enum):
    PENDING = "pending"
    PAID = "paid"
    FAILED = "failed"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


def _enum_values(members: type[enum.Enum]) -> list[str]:
    return [member.value for member in members]


class PaymentLink(Base):
    __tablename__ = "payment_links"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="payment_links_pkey"),
        UniqueConstraint(
            "merchant_id",
            "idempotency_key",
            name="uq_payment_links_merchant_idempotency",
        ),
        UniqueConstraint(
            "merchant_id",
            "reference",
            name="uq_payment_links_merchant_reference",
        ),
        CheckConstraint(
            "amount > 0 AND amount <= 2147483647",
            name=conv("ck_payment_links_amount"),
        ),
        CheckConstraint("currency = 'EGP'", name=conv("ck_payment_links_currency")),
        CheckConstraint(
            "char_length(description) >= 1",
            name=conv("ck_payment_links_description"),
        ),
        CheckConstraint(
            "char_length(idempotency_key) BETWEEN 1 AND 255",
            name=conv("ck_payment_links_idempotency_key"),
        ),
        CheckConstraint(
            "request_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_payment_links_request_sha256"),
        ),
        Index(
            "ix_payment_links_merchant_created",
            "merchant_id",
            desc("created_at"),
            desc("id"),
        ),
        Index(
            "ix_payment_links_merchant_status_created",
            "merchant_id",
            "status",
            desc("created_at"),
            desc("id"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    merchant_id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "merchants.id",
            name="fk_payment_links_merchant_id_merchants",
            ondelete="RESTRICT",
        ),
    )
    reference: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    description: Mapped[str] = mapped_column(String(500))
    status: Mapped[PaymentLinkStatus] = mapped_column(
        Enum(
            PaymentLinkStatus,
            name="payment_link_status",
            native_enum=True,
            create_type=False,
            values_callable=_enum_values,
        ),
        server_default=text("'pending'"),
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    idempotency_key: Mapped[str] = mapped_column(String(255))
    request_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
