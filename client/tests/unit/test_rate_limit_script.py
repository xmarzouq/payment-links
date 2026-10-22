import asyncio
import os

import pytest
from redis.asyncio import Redis

from app.db.session import create_redis_client
from app.services.rate_limit import LIMIT_SCRIPT

_WINDOW_MS = (60 * 1000) + 1000


@pytest.fixture
async def redis():
    client = create_redis_client(os.environ["REDIS_URL"])
    try:
        yield client
    finally:
        await client.aclose()


async def test_script_sets_ttl_on_first_increment(redis: Redis) -> None:
    key = "rl:v1:script-test:first"
    await redis.delete(key)
    try:
        result = await redis.eval(LIMIT_SCRIPT, 1, key, _WINDOW_MS)
        assert int(result[0]) == 1
        assert int(result[1]) > 0
        assert await redis.pttl(key) > 0
    finally:
        await redis.delete(key)


async def test_script_does_not_reset_ttl_on_later_increment(redis: Redis) -> None:
    key = "rl:v1:script-test:same"
    await redis.delete(key)
    try:
        first = await redis.eval(LIMIT_SCRIPT, 1, key, _WINDOW_MS)
        assert int(first[0]) == 1
        await asyncio.sleep(1.5)
        remaining = int(await redis.pttl(key))
        second = await redis.eval(LIMIT_SCRIPT, 1, key, _WINDOW_MS)
        assert int(second[0]) == 2
        assert await redis.get(key) == "2"
        assert int(second[1]) <= remaining + 1000
    finally:
        await redis.delete(key)
