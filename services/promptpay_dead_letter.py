"""Dead-letter queue for unmatched PromptPay callbacks.

When a PromptPay callback can't match any order, it's stored in the dead-letter
queue (WebhookEvent with retry_count > 0 and processing_error set). A periodic
Celery task retries matching. After MAX_RETRIES, the callback stays for manual review.

Retry strategy:
  - Immediate: 1 retry on first failure
  - After 10 minutes: 2nd retry
  - After 1 hour: 3rd retry (final automatic attempt)
  - After MAX_RETRIES: manual review only
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

import structlog
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from ..enums import LedgerEntryType, OrderStatus
from ..models import LedgerEntry, Order, WebhookEvent
from ..core.db_ops import acquire_automation_lock

logger = structlog.get_logger()

PROMPTPAY_PROVIDER = "promptpay"
MAX_RETRIES = 3
LOCK_NAME = "promptpay_dead_letter_retry"


async def mark_unmatched(
    db: AsyncSession,
    callback_id: str,
    body: dict,
    *,
    error: str = "no_matching_order",
) -> None:
    """Mark a callback as unmatched in the dead-letter queue.

    Called by handle_promptpay_callback when no matching order is found.
    Updates the existing WebhookEvent (already flushed) with retry info.
    """
    event = await db.scalar(
        select(WebhookEvent).where(
            WebhookEvent.provider == PROMPTPAY_PROVIDER,
            WebhookEvent.event_id == callback_id,
        )
    )
    if event:
        event.retry_count = 1
        event.processing_error = error
        event.processed = False
        await db.commit()


async def retry_dead_letters(db: AsyncSession) -> dict:
    """Retry all unmatched PromptPay callbacks in the dead-letter queue.

    Finds WebhookEvents that are unprocessed, have retry_count < MAX_RETRIES,
    and belong to the promptpay provider. Attempts to match against current orders.
    """
    async with acquire_automation_lock(db, LOCK_NAME, ttl_seconds=120) as acquired:
        if not acquired:
            return {"skipped": True, "reason": "lock_held_by_another_worker"}

        events = (await db.execute(
            select(WebhookEvent).where(
                WebhookEvent.provider == PROMPTPAY_PROVIDER,
                WebhookEvent.processed == False,  # noqa: E712
                WebhookEvent.processing_error.isnot(None),
                WebhookEvent.retry_count < MAX_RETRIES,
            ).order_by(WebhookEvent.created_at.asc())
        )).scalars().all()

        retried = matched = failed = 0
        for event in events:
            body = event.payload or {}
            callback_id = event.event_id
            result = await _retry_single_callback(db, callback_id, body, event.retry_count)
            retried += 1
            if result.get("matched"):
                matched += 1
            else:
                failed += 1

        await db.commit()
        return {
            "skipped": False,
            "retried": retried,
            "matched": matched,
            "failed": failed,
            "pending_manual_review": max(0, retried - matched),
        }


async def _retry_single_callback(
    db: AsyncSession,
    callback_id: str,
    body: dict,
    current_retry: int,
) -> dict:
    """Attempt to match a dead-lettered callback against current orders."""
    status = body.get("status", "success")
    if status != "success":
        return {"matched": False, "reason": "status_not_success"}

    order_id_ref = body.get("order_id")
    amount_thb = body.get("amount_thb", 0)

    order = None
    if order_id_ref:
        order = await db.scalar(
            select(Order).where(
                Order.platform == "promptpay",
                Order.platform_order_id == str(order_id_ref),
            )
        )

    if order is None and amount_thb:
        amount_cents = int(round(float(amount_thb) * 100))
        order = await db.scalar(
            select(Order).where(
                Order.status == OrderStatus.PENDING,
                Order.amount_cents == amount_cents,
                Order.currency == "THB",
            ).order_by(Order.created_at.desc())
        )

    if order is None:
        # Still no match — increment retry count
        event = await db.scalar(
            select(WebhookEvent).where(
                WebhookEvent.provider == PROMPTPAY_PROVIDER,
                WebhookEvent.event_id == callback_id,
            )
        )
        if event:
            event.retry_count = current_retry + 1
            if event.retry_count >= MAX_RETRIES:
                event.processing_error = f"exhausted_{MAX_RETRIES}_retries_needs_manual_review"
        logger.warning("dead_letter_retry_no_match", callback_id=callback_id, retry=event.retry_count if event else "?")
        return {"matched": False, "reason": "still_no_match"}

    # Found a match! Book the CHARGE entry
    already_charged = await db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.order_id == order.id,
            LedgerEntry.entry_type == LedgerEntryType.CHARGE,
            LedgerEntry.metadata_["promptpay_callback_id"].astext == callback_id,
        )
    )
    if already_charged is not None:
        # Already booked via another path
        event = await db.scalar(
            select(WebhookEvent).where(
                WebhookEvent.provider == PROMPTPAY_PROVIDER,
                WebhookEvent.event_id == callback_id,
            )
        )
        if event:
            event.processed = True
            event.processed_at = datetime.now(timezone.utc)
            event.processing_error = None
        return {"matched": True, "reason": "already_charged"}

    transaction_id = body.get("transaction_id", callback_id)

    db.add(LedgerEntry(
        order_id=order.id,
        entry_type=LedgerEntryType.CHARGE,
        amount_cents=order.amount_cents,
        currency=order.currency,
        description=f"PromptPay payment confirmed via dead-letter retry (txn: {transaction_id})",
        metadata_={
            "promptpay_callback_id": callback_id,
            "transaction_id": transaction_id,
            "amount_thb": amount_thb,
            "retry": True,
        },
    ))

    order.status = OrderStatus.PAID
    order.updated_at = datetime.now(timezone.utc)

    # Mark as resolved
    event = await db.scalar(
        select(WebhookEvent).where(
            WebhookEvent.provider == PROMPTPAY_PROVIDER,
            WebhookEvent.event_id == callback_id,
        )
    )
    if event:
        event.processed = True
        event.processed_at = datetime.now(timezone.utc)
        event.processing_error = None

    logger.info(
        "dead_letter_resolved",
        order_id=str(order.id),
        callback_id=callback_id,
        amount_cents=order.amount_cents,
    )
    return {"matched": True, "order_id": str(order.id)}


async def get_dead_letters(
    db: AsyncSession,
    *,
    include_exhausted: bool = True,
) -> list[dict]:
    """Return all dead-lettered callbacks for manual review.

    Returns list of dicts with callback_id, body, retry_count, error, created_at.
    """
    query = (
        select(WebhookEvent).where(
            WebhookEvent.provider == PROMPTPAY_PROVIDER,
            WebhookEvent.processed == False,  # noqa: E712
            WebhookEvent.processing_error.isnot(None),
        )
    )
    if not include_exhausted:
        query = query.where(WebhookEvent.retry_count < MAX_RETRIES)

    events = (await db.execute(
        query.order_by(WebhookEvent.created_at.asc())
    )).scalars().all()

    return [
        {
            "callback_id": e.event_id,
            "payload": e.payload,
            "retry_count": e.retry_count,
            "error": e.processing_error,
            "created_at": e.created_at.isoformat() if e.created_at else None,
        }
        for e in events
    ]
