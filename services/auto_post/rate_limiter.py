"""Atomic per-tenant/channel hourly and daily dispatch budgets."""
from __future__ import annotations

import hashlib
import json

from redis.exceptions import RedisError

_ACQUIRE = """
local now = tonumber(redis.call('TIME')[1])
local hour = math.floor(now / 3600)
local day = math.floor(now / 86400)
local oldhour = tonumber(redis.call('HGET', KEYS[1], 'hour') or '-1')
local oldday = tonumber(redis.call('HGET', KEYS[1], 'day') or '-1')
local hcount = tonumber(redis.call('HGET', KEYS[1], 'hcount') or '0')
local dcount = tonumber(redis.call('HGET', KEYS[1], 'dcount') or '0')
if oldhour ~= hour then hcount = 0 end
if oldday ~= day then dcount = 0 end
if hcount >= tonumber(ARGV[1]) or dcount >= tonumber(ARGV[2]) then return 0 end
redis.call('HSET', KEYS[1], 'hour', hour, 'day', day,
           'hcount', hcount + 1, 'dcount', dcount + 1)
redis.call('EXPIRE', KEYS[1], 172800)
return 1
"""


class RateLimitUnavailable(RuntimeError):
    """Rate storage is unavailable; the caller must not send."""


class RateLimiter:
    def __init__(self, redis, *, namespace: str = "outreach-rate-v1") -> None:
        self.redis = redis
        self.namespace = namespace

    async def acquire(self, tenant_id: str, channel: str, *, hourly: int = 50,
                      daily: int = 200) -> bool:
        """Reserve before sending. Failed attempts conservatively retain their slot.

        Database uniqueness separately prevents duplicate effects. Budget state
        uses the Redis server clock so workers cannot disagree about window resets.
        """
        if not tenant_id.strip() or not channel.strip() or hourly <= 0 or daily <= 0:
            raise ValueError("tenant, channel and positive limits required")
        scope = hashlib.sha256(json.dumps([tenant_id, channel]).encode()).hexdigest()
        try:
            result = await self.redis.eval(_ACQUIRE, 1, f"{self.namespace}:{{{scope}}}", hourly, daily)
        except (RedisError, OSError):
            raise RateLimitUnavailable("dispatch budget unavailable") from None
        return result == 1
