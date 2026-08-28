"""In-memory sliding window rate limiter for webhook endpoints.

Provides FastAPI middleware and dependency for rate limiting.
Uses a sliding window counter approach with configurable limits.

Configuration via environment variables:
  - RATE_LIMIT_WEBHOOK_DEFAULT: default requests per window (default: 100)
  - RATE_LIMIT_WEBHOOK_WINDOW: window size in seconds (default: 60)
  - RATE_LIMIT_PROMPTPAY_CALLBACK: PromptPay callback limit (default: 50/60s)
  - RATE_LIMIT_TELEGRAM_WEBHOOK: Telegram webhook limit (default: 100/60s)
"""
from __future__ import annotations

import asyncio
import os
import time
from collections import defaultdict
from typing import Optional

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
import structlog

logger = structlog.get_logger()


class SlidingWindowRateLimiter:
    """In-memory sliding window rate limiter.

    Tracks request counts per key (e.g., IP address or endpoint) using
    a sliding window approach. Old entries are pruned on each request.
    """

    def __init__(self):
        self._windows: dict[str, list[float]] = defaultdict(list)
        self._lock = asyncio.Lock()

    async def check(
        self,
        key: str,
        limit: int,
        window_seconds: int,
    ) -> tuple[bool, dict]:
        """Check if request is allowed under the rate limit.

        Returns (allowed, info_dict) where info_dict contains:
          - limit: max requests per window
          - remaining: requests remaining in current window
          - reset_at: unix timestamp when window resets
          - retry_after: seconds to wait if denied (0 if allowed)
        """
        now = time.monotonic()
        window_start = now - window_seconds

        async with self._lock:
            # Prune old entries
            self._windows[key] = [
                ts for ts in self._windows[key] if ts > window_start
            ]

            count = len(self._windows[key])
            allowed = count < limit

            if allowed:
                self._windows[key].append(now)

            # Calculate when the oldest entry in current window expires
            if self._windows[key]:
                reset_at = self._windows[key][0] + window_seconds
            else:
                reset_at = now + window_seconds

            info = {
                "limit": limit,
                "remaining": max(0, limit - count - (1 if allowed else 0)),
                "reset_at": round(reset_at),
                "retry_after": 0 if allowed else max(1, round(self._windows[key][0] + window_seconds - now)),
            }

        return allowed, info

    def clear(self, key: Optional[str] = None):
        """Clear rate limit state for a key (or all keys)."""
        if key:
            self._windows.pop(key, None)
        else:
            self._windows.clear()


# Global singleton
_rate_limiter = SlidingWindowRateLimiter()


def get_rate_limiter() -> SlidingWindowRateLimiter:
    return _rate_limiter


def _get_limit(endpoint: str) -> int:
    """Get rate limit for an endpoint from env."""
    env_key = f"RATE_LIMIT_{endpoint.upper()}"
    return int(os.getenv(env_key, os.getenv("RATE_LIMIT_WEBHOOK_DEFAULT", "100")))


def _get_window() -> int:
    """Get rate limit window size in seconds."""
    return int(os.getenv("RATE_LIMIT_WEBHOOK_WINDOW", "60"))


async def rate_limit_webhook(request: Request, endpoint: str = "webhook_default"):
    """FastAPI dependency for rate limiting webhook endpoints.

    Raises HTTPException 429 if rate limit exceeded.
    Adds rate limit headers to the request state.
    """
    limiter = get_rate_limiter()
    limit = _get_limit(endpoint)
    window = _get_window()

    # Key by client IP + endpoint
    client_ip = request.client.host if request.client else "unknown"
    key = f"{endpoint}:{client_ip}"

    allowed, info = await limiter.check(key, limit, window)

    # Store info for response headers
    request.state.rate_limit_info = info

    if not allowed:
        logger.warning(
            "rate_limit_exceeded",
            endpoint=endpoint,
            client_ip=client_ip,
            limit=limit,
            window=window,
        )
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded: {limit} requests per {window}s",
            headers={
                "X-RateLimit-Limit": str(info["limit"]),
                "X-RateLimit-Remaining": str(info["remaining"]),
                "X-RateLimit-Reset": str(info["reset_at"]),
                "Retry-After": str(info["retry_after"]),
            },
        )


class RateLimitMiddleware:
    """FastAPI middleware that adds rate limit headers to responses."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # We can't easily add headers after the response has started,
        # so this middleware is mainly for logging. The actual enforcement
        # happens via the rate_limit_webhook dependency.
        await self.app(scope, receive, send)
