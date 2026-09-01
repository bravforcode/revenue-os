"""PromptPay payment status webhook — receives bank callbacks and auto-reconciles.

When a bank confirms a PromptPay QR payment, it sends a callback to this endpoint.
The handler matches the payment against a pending order (via platform_order_id or
metadata reference) and books ledger entries via reconcile_payouts.

Security:
  - HR-05: Callback verified via HMAC-SHA256 using PROMPTPAY_WEBHOOK_SECRET
  - Idempotent: same callback_id is never processed twice (WebhookEvent dedup)
"""
from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime, timezone
from typing import Optional

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..enums import LedgerEntryType, OrderStatus
from ..models import LedgerEntry, Order, WebhookEvent

logger = structlog.get_logger()

PROMPTPAY_PROVIDER = "promptpay"


def _webhook_secret() -> str:
    return os.getenv("PROMPTPAY_WEBHOOK_SECRET", "")


# ── HMAC verification (HR-05) ──────────────────────────────────────────────

def verify_promptpay_callback(body: bytes, signature: str) -> bool:
    """Verify PromptPay callback HMAC-SHA256 signature.

    Fails closed: returns False on any error.
    """
    secret = _webhook_secret()
    if not secret:
        logger.warning("promptpay_callback_no_secret_configured")
        return False
    if not signature:
        return False
    try:
        computed = hmac.HMAC(
            secret.encode("utf-8"), body, hashlib.sha256
        ).digest()
        import base64
        expected = base64.b64encode(computed).decode("utf-8")
        return hmac.compare_digest(expected, signature)
    except Exception as exc:
        logger.warning("promptpay_callback_verify_error", err=str(exc))
        return False


# ── Callback processing ────────────────────────────────────────────────────

async def handle_promptpay_callback(
    db: AsyncSession,
    body: dict,
    *,
    callback_id: Optional[str] = None,
) -> dict:
    """Process an incoming PromptPay payment confirmation callback.

    Expected body shape:
    {
        "callback_id": "unique-id-from-bank",
        "transaction_id": "bank-transaction-id",
        "order_id": "platform-order-id",   # optional — try matching
        "amount_thb": 199.50,
        "status": "success",                # success | pending | failed
        "paid_at": "2026-08-28T10:30:00Z",
        "qr_payload": "000201..."           # original QR payload
    }
    """
    callback_id = callback_id or body.get("callback_id") or body.get("transaction_id")
    if not callback_id:
        return {"processed": False, "reason": "no_callback_id"}

    # Idempotent: check if we already processed this callback
    existing = await db.scalar(
        select(WebhookEvent).where(
            WebhookEvent.provider == PROMPTPAY_PROVIDER,
            WebhookEvent.event_id == callback_id,
        )
    )
    if existing is not None:
        return {"processed": False, "reason": "duplicate", "callback_id": callback_id}

    # Record the webhook event (dedup)
    db.add(WebhookEvent(
        provider=PROMPTPAY_PROVIDER,
        event_id=callback_id,
        event_type="payment_confirmed",
        platform="promptpay",
        platform_event_id=callback_id,
        payload=body,
        processed=False,
    ))
    await db.flush()

    status = body.get("status", "success")
    if status != "success":
        return {"processed": False, "reason": f"status_not_success: {status}", "callback_id": callback_id}

    # Try to match against a pending order
    order_id_ref = body.get("order_id")
    amount_thb = body.get("amount_thb", 0)
    paid_at_str = body.get("paid_at", "")
    transaction_id = body.get("transaction_id", callback_id)

    order = None
    if order_id_ref:
        # Try matching by platform_order_id on promptpay platform
        order = await db.scalar(
            select(Order).where(
                Order.platform == "promptpay",
                Order.platform_order_id == str(order_id_ref),
            )
        )

    if order is None and amount_thb:
        # Fallback: find a pending order with matching amount (latest first)
        amount_cents = int(round(float(amount_thb) * 100))
        order = await db.scalar(
            select(Order).where(
                Order.status == OrderStatus.PENDING,
                Order.amount_cents == amount_cents,
                Order.currency == "THB",
            ).order_by(Order.created_at.desc())
        )

    if order is None:
        # Commit WebhookEvent + mark as dead-letter for retry
        from ..services.promptpay_dead_letter import mark_unmatched
        await mark_unmatched(db, callback_id, body, error="no_matching_order")

        # Publish dead-letter notification via WebSocket
        try:
            from ..core.notifications import publish_dead_letter_event
            await publish_dead_letter_event(
                callback_id=callback_id,
                amount_cents=int(round(float(amount_thb) * 100)) if amount_thb else 0,
                reason="no_matching_order",
            )
        except Exception:
            pass

        logger.warning("promptpay_no_matching_order", callback_id=callback_id, amount_thb=amount_thb)
        return {
            "processed": True,
            "matched": False,
            "reason": "no_matching_order",
            "callback_id": callback_id,
        }

    # Book a CHARGE ledger entry for the payment (HR-04: append-only)
    already_charged = await db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.order_id == order.id,
            LedgerEntry.entry_type == LedgerEntryType.CHARGE,
            LedgerEntry.metadata_["promptpay_callback_id"].astext == callback_id,
        )
    )
    if already_charged is not None:
        return {"processed": True, "matched": True, "order_id": str(order.id), "reason": "already_charged"}

    db.add(LedgerEntry(
        order_id=order.id,
        entry_type=LedgerEntryType.CHARGE,
        amount_cents=order.amount_cents,
        currency=order.currency,
        description=f"PromptPay payment confirmed (txn: {transaction_id})",
        metadata_={
            "promptpay_callback_id": callback_id,
            "transaction_id": transaction_id,
            "amount_thb": amount_thb,
        },
    ))

    # Advance order status to PAID (HR-10: mutations via ledger path)
    order.status = OrderStatus.PAID
    order.updated_at = datetime.now(timezone.utc)

    # Mark webhook as processed
    event = await db.scalar(
        select(WebhookEvent).where(
            WebhookEvent.provider == PROMPTPAY_PROVIDER,
            WebhookEvent.event_id == callback_id,
        )
    )
    if event:
        event.processed = True
        event.processed_at = datetime.now(timezone.utc)

    await db.commit()

    # Publish real-time notification via WebSocket
    try:
        from ..core.notifications import publish_payment_event
        await publish_payment_event(
            event_type="payment.confirmed",
            callback_id=callback_id,
            order_id=str(order.id),
            amount_cents=order.amount_cents,
            matched=True,
        )
    except Exception:
        pass

    logger.info(
        "promptpay_payment_confirmed",
        order_id=str(order.id),
        amount_cents=order.amount_cents,
        callback_id=callback_id,
    )

    return {
        "processed": True,
        "matched": True,
        "order_id": str(order.id),
        "amount_cents": order.amount_cents,
        "status": "paid",
    }
