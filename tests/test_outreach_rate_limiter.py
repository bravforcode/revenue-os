import asyncio
from uuid import uuid4

import pytest
from redis.asyncio import Redis

from revenue_os.services.auto_post.rate_limiter import RateLimiter, RateLimitUnavailable


async def test_atomic_rate_limit_shared_between_workers():
    redis = Redis.from_url("redis://localhost:6379/15")
    namespace = "outreach-test-" + uuid4().hex
    first = RateLimiter(redis, namespace=namespace)
    second = RateLimiter(redis, namespace=namespace)
    try:
        results = await asyncio.gather(*[
            (first if index % 2 else second).acquire("tenant-a", "email", hourly=3, daily=5)
            for index in range(12)
        ])
        assert sum(results) == 3
        assert await first.acquire("tenant-b", "email", hourly=3, daily=5)
        assert await first.acquire("tenant-a", "line", hourly=3, daily=5)
    finally:
        keys = [key async for key in redis.scan_iter(match=namespace + ":*")]
        if keys:
            await redis.delete(*keys)
        await redis.aclose()


async def test_redis_outage_fails_closed():
    redis = Redis(host="127.0.0.1", port=1, socket_connect_timeout=0.1)
    try:
        with pytest.raises(RateLimitUnavailable):
            await RateLimiter(redis).acquire("tenant-a", "email")
    finally:
        await redis.aclose()


async def test_invalid_limits_do_not_call_redis():
    with pytest.raises(ValueError):
        await RateLimiter(None).acquire("", "email")
    with pytest.raises(ValueError):
        await RateLimiter(None).acquire("tenant", "email", hourly=0)
