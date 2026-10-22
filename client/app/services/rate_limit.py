import math
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast
from uuid import UUID

from redis.asyncio import Redis

LIMIT_SCRIPT = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
  redis.call("PEXPIRE", KEYS[1], ARGV[1])
end
local ttl = redis.call("PTTL", KEYS[1])
if ttl < 0 then
  redis.call("PEXPIRE", KEYS[1], ARGV[1])
  ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""


@dataclass(frozen=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: int


def utcnow() -> datetime:
    return datetime.now(UTC)


async def merchant_rate_limit(
    redis: Redis,
    *,
    merchant_id: UUID,
    now: datetime,
    max_requests: int,
    window_seconds: int,
) -> RateLimitDecision:
    bucket = int(now.timestamp()) // window_seconds
    key = f"rl:v1:{merchant_id}:{bucket}"
    pexpire_ms = (window_seconds * 1000) + 1000
    # redis-py 5 types *keys_and_args as list, which does not match EVAL.
    script_eval = cast(Any, redis.eval)
    result: Any = await script_eval(LIMIT_SCRIPT, 1, key, pexpire_ms)
    current = int(result[0])
    ttl_ms = int(result[1])
    retry_after_seconds = max(1, math.ceil(ttl_ms / 1000))
    return RateLimitDecision(
        allowed=current <= max_requests,
        retry_after_seconds=retry_after_seconds,
    )
