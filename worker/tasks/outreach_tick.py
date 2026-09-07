"""Scheduled outreach dispatch and retention, with all delivery flags default off."""
import asyncio
import os
from contextlib import asynccontextmanager

import httpx
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ...models import ProviderConnection
from ...services.auto_post.capabilities import flag
from ...services.auto_post.channels.messages import MessageAdapter
from ...services.auto_post.channels.publishers import PublishAdapter
from ...services.auto_post.crypto import EnvelopeCipher
from ...services.auto_post.rate_limiter import RateLimiter
from ...services.auto_post.sequencer import publish_due, purge_retention, send_due


@asynccontextmanager
async def tick_session():
    # Celery invokes asyncio.run for each job. Own the pool inside that loop;
    # never reuse or dispose another task's globally cached asyncpg engine.
    database_url = os.getenv("DATABASE_URL", "")
    if not database_url:
        raise RuntimeError("DATABASE_URL is required for outreach worker")
    engine = create_async_engine(database_url, pool_pre_ping=True)
    try:
        sessions = async_sessionmaker(engine, expire_on_commit=False)
        async with sessions() as db:
            yield db
            await db.commit()
    finally:
        await engine.dispose()


async def run_tick():
    async with tick_session() as db:
        purged = await purge_retention(db)
        await db.commit()
        if not flag("OUTREACH_ENABLED"):
            return {"status": "disabled", "purged": purged}
        tenants = list((await db.scalars(select(ProviderConnection.tenant_id).where(
            ProviderConnection.tenant_id != "__legacy_unassigned__").distinct())).all())
        redis = Redis.from_url(os.getenv("REDIS_URL", os.getenv("CELERY_BROKER_URL", "redis://localhost:6379/0")))
        results = []
        try:
            async with httpx.AsyncClient() as client:
                for tenant_id in tenants:
                    results.extend(await send_due(db, tenant_id, cipher=EnvelopeCipher(),
                        adapter_factory=lambda channel, credentials: MessageAdapter(channel, credentials, client),
                        rate_limiter=RateLimiter(redis)))
                    results.extend(await publish_due(db, tenant_id, cipher=EnvelopeCipher(),
                        adapter_factory=lambda channel, credentials: PublishAdapter(channel, credentials, client),
                        rate_limiter=RateLimiter(redis)))
        finally:
            await redis.aclose()
        return {"status": "completed", "purged": purged, "attempts": len(results)}


def outreach_tick():
    return asyncio.run(run_tick())
