import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.exceptions import RedisError

from app.api.health import router as health_router
from app.api.v1 import router as api_router
from app.core.config import get_settings
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging
from app.db.seed import seed_dev_merchants
from app.db.session import close_database, create_redis_client, open_database

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    open_database()
    app.state.redis = create_redis_client(settings.redis_url)
    try:
        await app.state.redis.ping()
    except RedisError:
        logger.warning("Redis ping failed")
    try:
        if settings.app_env == "dev":
            await seed_dev_merchants()
        yield
    finally:
        await close_database()
        try:
            await app.state.redis.aclose()
        except Exception:
            logger.warning("Redis close failed", exc_info=True)


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    app = FastAPI(lifespan=lifespan)
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_router)
    return app


app = create_app()
