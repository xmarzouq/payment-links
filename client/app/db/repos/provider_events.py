from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.repos.base import BaseRepository
from app.models.provider_event import ProviderEvent


class ProviderEventRepository(BaseRepository[ProviderEvent]):
    def __init__(self) -> None:
        super().__init__(ProviderEvent)

    async def get_by_event_id(
        self,
        session: AsyncSession,
        *,
        event_id: str,
    ) -> ProviderEvent | None:
        stmt = select(ProviderEvent).where(ProviderEvent.event_id == event_id)
        return await session.scalar(stmt)
