"""Rate limiter tests — sliding window, header generation, limit enforcement."""
import asyncio
import pytest
from unittest.mock import MagicMock, AsyncMock

from graxia.packages.revenue_os.core.rate_limiter import (
    SlidingWindowRateLimiter,
    _get_limit,
    _get_window,
)


@pytest.mark.asyncio
async def test_allows_under_limit():
    limiter = SlidingWindowRateLimiter()
    allowed, info = await limiter.check("test:1", limit=5, window_seconds=60)
    assert allowed is True
    assert info["remaining"] == 4
    assert info["limit"] == 5


@pytest.mark.asyncio
async def test_blocks_at_limit():
    limiter = SlidingWindowRateLimiter()
    for _ in range(5):
        await limiter.check("test:2", limit=5, window_seconds=60)
    allowed, info = await limiter.check("test:2", limit=5, window_seconds=60)
    assert allowed is False
    assert info["remaining"] == 0
    assert info["retry_after"] > 0


@pytest.mark.asyncio
async def test_different_keys_independent():
    limiter = SlidingWindowRateLimiter()
    for _ in range(5):
        await limiter.check("test:3", limit=5, window_seconds=60)
    # Different key is not affected
    allowed, _ = await limiter.check("test:4", limit=5, window_seconds=60)
    assert allowed is True


@pytest.mark.asyncio
async def test_window_expiry():
    """Entries should expire after the window."""
    limiter = SlidingWindowRateLimiter()
    # Use a very short window
    for _ in range(3):
        await limiter.check("test:5", limit=3, window_seconds=0)
    # After the window, new requests should be allowed
    allowed, _ = await limiter.check("test:5", limit=3, window_seconds=0)
    assert allowed is True


@pytest.mark.asyncio
async def test_clear_specific_key():
    limiter = SlidingWindowRateLimiter()
    for _ in range(5):
        await limiter.check("test:6", limit=5, window_seconds=60)
    limiter.clear("test:6")
    allowed, _ = await limiter.check("test:6", limit=5, window_seconds=60)
    assert allowed is True


@pytest.mark.asyncio
async def test_clear_all():
    limiter = SlidingWindowRateLimiter()
    for _ in range(5):
        await limiter.check("test:7", limit=5, window_seconds=60)
    limiter.clear()
    allowed, _ = await limiter.check("test:7", limit=5, window_seconds=60)
    assert allowed is True


@pytest.mark.asyncio
async def test_info_has_reset_at():
    limiter = SlidingWindowRateLimiter()
    allowed, info = await limiter.check("test:8", limit=5, window_seconds=60)
    assert "reset_at" in info
    assert info["reset_at"] > 0


def test_get_limit_from_env(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_PROMPTPAY_CALLBACK", "30")
    assert _get_limit("promptpay_callback") == 30


def test_get_limit_default(monkeypatch):
    monkeypatch.delenv("RATE_LIMIT_WEBHOOK_DEFAULT", raising=False)
    monkeypatch.delenv("RATE_LIMIT_FOO", raising=False)
    assert _get_limit("foo") == 100


def test_get_window_from_env(monkeypatch):
    monkeypatch.setenv("RATE_LIMIT_WEBHOOK_WINDOW", "30")
    assert _get_window() == 30


def test_get_window_default(monkeypatch):
    monkeypatch.delenv("RATE_LIMIT_WEBHOOK_WINDOW", raising=False)
    assert _get_window() == 60
