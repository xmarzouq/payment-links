from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, ConfigDict, Field, field_validator

from app.models.payment_link import PaymentLinkStatus
from app.schemas.base import BaseSchema

_REFERENCE_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"
_IDEMPOTENCY_KEY_PATTERN = r"^[\x21-\x7e]+$"


class PaymentLinkCreate(BaseSchema):
    model_config = ConfigDict(extra="forbid", strict=True)

    reference: str = Field(pattern=_REFERENCE_PATTERN)
    amount: int = Field(gt=0, le=2147483647)
    currency: Literal["EGP"]
    description: str = Field(min_length=1, max_length=500)
    expires_at: AwareDatetime | None = Field(default=None, strict=False)

    @field_validator("reference")
    @classmethod
    def reject_reserved_prefix(cls, value: str) -> str:
        if value.startswith("migref_"):
            raise ValueError("reference must not start with migref_")
        return value


class PaymentLinkResponse(BaseSchema):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    reference: str
    amount: int
    currency: str
    description: str
    status: PaymentLinkStatus
    expires_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PaymentLinkPage(BaseSchema):
    items: list[PaymentLinkResponse]
    next_cursor: str | None
    has_more: bool


class PaymentLinkListQuery(BaseSchema):
    status: PaymentLinkStatus | None = None
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = None


class PaymentLinkPath(BaseSchema):
    link_id: UUID


class IdempotencyKeyHeader(BaseSchema):
    idempotency_key: str = Field(
        min_length=1,
        max_length=255,
        pattern=_IDEMPOTENCY_KEY_PATTERN,
    )
