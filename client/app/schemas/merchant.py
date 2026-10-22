from uuid import UUID

from app.schemas.base import BaseSchema


class MerchantClaims(BaseSchema):
    merchant_id: UUID
    display_name: str
    key_id: UUID
