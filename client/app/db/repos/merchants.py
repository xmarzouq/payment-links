from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repos.base import BaseRepository
from app.models.merchant import Merchant


class MerchantRepository(BaseRepository[Merchant]):
    def __init__(self) -> None:
        super().__init__(Merchant)

    async def get_by_key_sha256(
        self,
        session: AsyncSession,
        digest: str,
    ) -> Merchant | None:
        stmt = select(Merchant).where(Merchant.api_key_sha256 == digest)
        return await session.scalar(stmt)
