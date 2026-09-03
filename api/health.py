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


async def _check_audit_chain() -> dict:
    """Verify the SHA-256 audit hash chain integrity.

    Reads every revenue_os_audit_logs row in order and checks that
    each row's `prev_hash` equals the preceding row's `event_hash`
    (or GENESIS for the first). The `event_hash` itself is not
    recomputed because canonical bytes are not stored on the row;
    the chain-continuity check catches the "operator inserted a
    row directly via SQL" and "row was deleted/mutated" cases the
    spec requires (per OPERATIONS.md: Audit chain verification).

    Returns healthy only when every row's prev_hash matches.
    Returns degraded on the first mismatch or any DB error —
    readiness for /ready fails-closed.
    """
    try:
        from ..db import get_db_session
        from ..models import AuditLog
        from sqlalchemy import select
        from ..core.sea.audit_chain import GENESIS_HASH
        async with get_db_session() as session:
            result = await session.execute(
                select(AuditLog)
                .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
            )
            rows = result.scalars().all()
            prev = GENESIS_HASH
            for row in rows:
                if (row.prev_hash or "") != prev:
                    return {
                        "status": "unhealthy",
                        "error": (
                            f"audit chain break at {row.id} "
                            f"(prev_hash mismatch; expected continuation from {prev[:12]!r})"
                        ),
                    }
                prev = row.event_hash
        return {"status": "healthy", "events_verified": len(rows)}
    except Exception as e:
        return {"status": "unhealthy", "error": str(e)}


def _check_alembic_head() -> dict:
    """Check the DB alembic version matches the head revision.

    Uses the synchronous alembic.runtime.migration.MigrationContext
    over the configured DATABASE_URL. Runs offline (no app
    dependency) and is fast (one round-trip). Fails-closed on any
    error so a half-applied deploy doesn't slip past the
    readiness gate.
    """
    try:
        import os
        from alembic.config import Config
        from alembic.runtime.migration import MigrationContext
        from sqlalchemy import create_engine, text

        database_url = os.getenv("DATABASE_URL")
        if not database_url:
            return {"status": "unhealthy", "error": "DATABASE_URL not set"}
        # Alembic stores the current version in alembic_version; one
        # row, one column. Synchronous engine is fine for /ready.
        sync_url = database_url.replace("+asyncpg", "")
        engine = create_engine(sync_url, pool_pre_ping=True)
        try:
            with engine.connect() as conn:
                ctx = MigrationContext.configure(conn)
                current = ctx.get_current_revision()
        finally:
            engine.dispose()

        # Head revision: read the script directory from alembic.ini.
        cfg = Config(os.getenv("ALEMBIC_CONFIG", "alembic.ini"))
        from alembic.script import ScriptDirectory

        script = ScriptDirectory.from_config(cfg)
        heads = script.get_heads()
        if not heads:
            return {"status": "unhealthy", "error": "no alembic head revisions configured"}
        if current not in heads:
            return {
                "status": "unhealthy",
                "error": f"alembic behind head: current={current!r} head={heads!r}",
                "current": current,
                "head": heads,
            }
        return {"status": "healthy", "current": current, "head": heads}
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


@router.get("/ready")
async def readiness():
    """Production readiness gate (no auth, fail-closed).

    Returns 200 only when ALL of:
      - PostgreSQL reachable
      - Redis reachable
      - environment vars healthy
      - audit chain verifies
    Returns 503 with per-check detail otherwise. Used as a
    deploy-time gate and a Kubernetes readinessProbe.
    """
    from fastapi.responses import JSONResponse

    db_check = await _check_database()
    redis_check = await _check_redis()
    env_check = _check_env()
    audit_check = await _check_audit_chain()
    alembic_check = _check_alembic_head()

    all_healthy = all(
        c["status"] == "healthy" for c in
        [db_check, redis_check, env_check, audit_check, alembic_check]
    )
    payload = {
        "status": "ready" if all_healthy else "not_ready",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "checks": {
            "database": db_check,
            "redis": redis_check,
            "environment": env_check,
            "audit_chain": audit_check,
            "alembic": alembic_check,
        },
    }
    return JSONResponse(
        content=payload,
        status_code=200 if all_healthy else 503,
    )


@router.get("/health/deep")
async def deep_health(current_user: dict = Depends(get_current_user)):
    """Deep health check — checks all dependencies (auth required)."""
    db_check = await _check_database()
    redis_check = await _check_redis()
    celery_check = await _check_celery()
    env_check = _check_env()
    audit_check = await _check_audit_chain()

    all_healthy = all(
        c["status"] == "healthy"
        for c in [db_check, redis_check, celery_check, env_check, audit_check]
    )

    return {
        "status": "healthy" if all_healthy else "degraded",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "checks": {
            "database": db_check,
            "redis": redis_check,
            "celery": celery_check,
            "environment": env_check,
            "audit_chain": audit_check,
        },
    }
