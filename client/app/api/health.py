import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.db import get_db, get_redis
from app.schemas.health import HealthResponse, ReadyResponse

logger = logging.getLogger(__name__)

router = APIRouter()

Probe = Literal["up", "down"]
ReadyStatus = Literal["ok", "degraded"]


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/ready", response_model=ReadyResponse)
async def ready(
    session: Annotated[AsyncSession, Depends(get_db)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> JSONResponse:
    postgres: Probe = "down"
    redis_status: Probe = "down"
    try:
        await session.execute(text("SELECT 1"))
        postgres = "up"
    except SQLAlchemyError as exc:
        logger.warning("Readiness postgres check failed: %s", type(exc).__name__)
        postgres = "down"
    try:
        await redis.ping()
        redis_status = "up"
    except RedisError as exc:
        logger.warning("Readiness redis check failed: %s", type(exc).__name__)
        redis_status = "down"

    status: ReadyStatus
    if postgres == "down":
        status = "degraded"
        code = 503
    elif redis_status == "down":
        status = "degraded"
        code = 200
    else:
        status = "ok"
        code = 200

    body = ReadyResponse(status=status, postgres=postgres, redis=redis_status)
    return JSONResponse(status_code=code, content=body.model_dump())
