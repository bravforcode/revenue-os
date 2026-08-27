"""PromptPay dead-letter retry — scheduled Celery task.

Retries unmatched PromptPay callbacks that are in the dead-letter queue.
Runs every 15 minutes to pick up callbacks that now match orders created
after the original callback arrived.
"""
from __future__ import annotations

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_db_session
from ...core.db_ops import acquire_automation_lock
from ...services.promptpay_dead_letter import retry_dead_letters

logger = structlog.get_logger()

LOCK_NAME = "promptpay_dead_letter_retry"


async def promptpay_dead_letter_retry_with_db(db: AsyncSession) -> dict:
    """Retry dead-lettered PromptPay callbacks."""
    result = await retry_dead_letters(db)
    logger.info("dead_letter_retry_run", result=result)
    return result


def promptpay_dead_letter_retry():
    """Sync wrapper for Celery task execution."""
    import asyncio

    async def _impl():
        async with get_db_session() as db:
            return await promptpay_dead_letter_retry_with_db(db)

    return asyncio.run(_impl())
