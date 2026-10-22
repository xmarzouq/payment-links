from typing import Literal

from pydantic import AwareDatetime, ConfigDict, Field

from app.models.provider_event import EventOutcome
from app.schemas.base import BaseSchema

_SIGNATURE_PATTERN = r"^[0-9a-f]{64}$"


class SignatureHeader(BaseSchema):
    """X-Signature contract. The route returns 401 itself; this schema is not a dependency."""

    x_signature: str = Field(pattern=_SIGNATURE_PATTERN)


class WebhookPayload(BaseSchema):
    model_config = ConfigDict(extra="forbid", strict=True)

    event_id: str = Field(min_length=1, max_length=128)
    type: Literal["payment.succeeded", "payment.failed"]
    payment_link_id: str = Field(min_length=1, max_length=128)
    amount: int = Field(ge=0, le=2147483647)
    occurred_at: AwareDatetime = Field(strict=False)


class WebhookResponse(BaseSchema):
    event_id: str
    outcome: EventOutcome
    duplicate: bool
