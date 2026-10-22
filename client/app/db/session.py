import redis.asyncio as redis_asyncio
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import get_settings

engine: AsyncEngine | None = None
AsyncSessionFactory: async_sessionmaker[AsyncSession] | None = None


def open_database() -> None:
    global engine, AsyncSessionFactory
    if engine is not None and AsyncSessionFactory is not None:
        return
    settings = get_settings()
    engine = create_async_engine(
        settings.database_dsn,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        pool_timeout=30,
        pool_recycle=1800,
        echo=settings.app_env == "dev",
    )
    AsyncSessionFactory = async_sessionmaker(
        engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )


async def close_database() -> None:
    global engine, AsyncSessionFactory
    current = engine
    engine = None
    AsyncSessionFactory = None
    if current is not None:
        await current.dispose()


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    if AsyncSessionFactory is None:
        open_database()
    if AsyncSessionFactory is None:
        raise RuntimeError("Database session factory is not initialized")
    return AsyncSessionFactory


def create_redis_client(url: str) -> Redis:
    return redis_asyncio.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=1.0,
        socket_timeout=1.0,
    )
