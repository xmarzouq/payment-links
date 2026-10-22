import logging
from typing import Annotated

from fastapi import Depends, HTTPException
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.api.deps.auth import require_merchant
from app.api.deps.db import get_redis
from app.core.config import get_settings
from app.schemas.merchant import MerchantClaims
from app.services.rate_limit import merchant_rate_limit, utcnow

logger = logging.getLogger(__name__)


async def limit_merchant(
    claims: Annotated[MerchantClaims, Depends(require_merchant)],
    redis: Annotated[Redis, Depends(get_redis)],
) -> None:
    settings = get_settings()
    try:
        decision = await merchant_rate_limit(
            redis,
            merchant_id=claims.merchant_id,
            now=utcnow(),
            max_requests=settings.merchant_rate_limit_max,
            window_seconds=settings.merchant_rate_limit_window_seconds,
        )
    except RedisError as exc:
        logger.warning("rate limiter redis error: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "redis_unavailable",
                "message": "Rate limiter unavailable",
            },
        ) from exc
    if not decision.allowed:
        raise HTTPException(
            status_code=429,
            detail={"code": "rate_limited", "message": "Too many requests"},
            headers={"Retry-After": str(decision.retry_after_seconds)},
        )
