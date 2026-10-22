from typing import Generic, TypeVar

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):  # noqa: UP046
    def __init__(self, model: type[ModelT]) -> None:
        self.model = model

    def add(self, session: AsyncSession, row: ModelT) -> None:
        session.add(row)

    async def flush(self, session: AsyncSession) -> None:
        await session.flush()
