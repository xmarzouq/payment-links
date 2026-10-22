import enum
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import conv

from app.db.base import Base


class EventOutcome(str, enum.Enum):
    APPLIED = "applied"
    IGNORED_TERMINAL = "ignored_terminal"
    AMOUNT_MISMATCH = "amount_mismatch"
    UNKNOWN_LINK = "unknown_link"


class ProviderEvent(Base):
    __tablename__ = "provider_events"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="provider_events_pkey"),
        UniqueConstraint("event_id", name="uq_provider_events_event_id"),
        CheckConstraint(
            "event_type IN ('payment.succeeded', 'payment.failed')",
            name=conv("ck_provider_events_event_type"),
        ),
        CheckConstraint(
            "outcome IN ('applied', 'ignored_terminal', 'amount_mismatch', 'unknown_link')",
            name=conv("ck_provider_events_outcome"),
        ),
        CheckConstraint(
            "amount >= 0 AND amount <= 2147483647",
            name=conv("ck_provider_events_amount"),
        ),
        CheckConstraint(
            "payload_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_provider_events_payload_sha256"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    event_id: Mapped[str] = mapped_column(String(128))
    payload_sha256: Mapped[str] = mapped_column(String(64))
    provider_payment_link_id: Mapped[str] = mapped_column(String(128))
    payment_link_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "payment_links.id",
            name="fk_provider_events_payment_link_id_payment_links",
            ondelete="RESTRICT",
        ),
    )
    event_type: Mapped[str] = mapped_column(String(32))
    amount: Mapped[int] = mapped_column(Integer)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    outcome: Mapped[EventOutcome] = mapped_column(
        Enum(
            EventOutcome,
            native_enum=False,
            create_constraint=False,
            length=32,
            values_callable=lambda members: [member.value for member in members],
        ),
    )
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
