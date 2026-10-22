from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.sql.elements import conv

from app.db.base import Base


class Merchant(Base):
    __tablename__ = "merchants"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="merchants_pkey"),
        UniqueConstraint("api_key_id", name="uq_merchants_api_key_id"),
        UniqueConstraint("api_key_sha256", name="uq_merchants_api_key_sha256"),
        CheckConstraint(
            "char_length(api_key_sha256) = 64",
            name=conv("ck_merchants_api_key_sha256_len"),
        ),
        CheckConstraint(
            "api_key_sha256 ~ '^[0-9a-f]{64}$'",
            name=conv("ck_merchants_api_key_sha256_hex"),
        ),
    )

    id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    display_name: Mapped[str] = mapped_column(String(120))
    api_key_id: Mapped[UUID] = mapped_column(PG_UUID(as_uuid=True))
    api_key_sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
    )
