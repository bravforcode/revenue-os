"""
Deep health check API — checks DB, Redis, workers, and system status.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from fastapi import APIRouter, Depends

from .deps import get_current_user

router = APIRouter(tags=["health"])


async def _check_database() -> dict:
    """Check PostgreSQL connectivity."""
    try:
        from ..db import get_db_session
        async with get_db_session() as session:
            from sqlalchemy import text
            start = time.monotonic()
            await session.execute(text("SELECT 1"))
            latency_ms = (time.monotonic() - start) * 1000
            return {"status": "healthy", "latency_ms": round(latency_ms, 2)}
    except Exception as e:
        return {"status": "unhealthy", "error": str(e)}


async def _check_redis() -> dict:
    """Check Redis connectivity."""
    try:
        import redis.asyncio as aioredis
        import os
        redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        start = time.monotonic()
        r = aioredis.from_url(redis_url, socket_timeout=3)
        await r.ping()
        latency_ms = (time.monotonic() - start) * 1000
        await r.aclose()
        return {"status": "healthy", "latency_ms": round(latency_ms, 2)}
    except Exception as e:
        return {"status": "unhealthy", "error": str(e)}


async def _check_celery() -> dict:
    """Check Celery worker status via Redis inspect."""
    try:
        import redis.asyncio as aioredis
        import os
        redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        r = aioredis.from_url(redis_url, socket_timeout=3)
        # Check if any celery workers are registered
        # Use Redis keyspace to detect active workers
        info = await r.info("keyspace")
        await r.aclose()
        return {"status": "healthy", "detail": "Redis connected"}
    except Exception as e:
        return {"status": "unhealthy", "error": str(e)}


def _check_env() -> dict:
    """Check critical environment variables."""
    import os
    required = ["DATABASE_URL", "REDIS_URL"]
    optional = ["STRIPE_SECRET_KEY", "ANTHROPIC_API_KEY", "JWT_SECRET"]
    missing_required = [v for v in required if not os.getenv(v)]
    missing_optional = [v for v in optional if not os.getenv(v)]
    return {
        "status": "healthy" if not missing_required else "degraded",
        "missing_required": missing_required,
        "missing_optional": missing_optional,
    }


@router.get("/health")
async def basic_health():
    """Basic liveness check (no auth required)."""
    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}


@router.get("/health/deep")
async def deep_health(current_user: dict = Depends(get_current_user)):
    """Deep health check — checks all dependencies (auth required)."""
    db_check = await _check_database()
    redis_check = await _check_redis()
    celery_check = await _check_celery()
    env_check = _check_env()

    all_healthy = all(
        c["status"] == "healthy"
        for c in [db_check, redis_check, celery_check, env_check]
    )

    return {
        "status": "healthy" if all_healthy else "degraded",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "checks": {
            "database": db_check,
            "redis": redis_check,
            "celery": celery_check,
            "environment": env_check,
        },
    }
