"""PromptPay payment status webhook tests — callback handling, HMAC, auto-reconcile."""
import base64
import hashlib
import hmac as hmac_mod
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import (
    LedgerEntryType, OrderStatus, ProductStatus,
)
from graxia.packages.revenue_os.models import LedgerEntry, Order, Product, WebhookEvent
from graxia.packages.revenue_os.services.promptpay_service import (
    handle_promptpay_callback,
    verify_promptpay_callback,
)


# ── HMAC verification ───────────────────────────────────────────────────────

def test_verify_callback_valid(monkeypatch):
    body = b'{"callback_id":"cb-1"}'
    secret = "pp_secret_123"
    monkeypatch.setenv("PROMPTPAY_WEBHOOK_SECRET", secret)
    sig = base64.b64encode(
        hmac_mod.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    ).decode("utf-8")
    assert verify_promptpay_callback(body, sig) is True


def test_verify_callback_invalid_sig(monkeypatch):
    monkeypatch.setenv("PROMPTPAY_WEBHOOK_SECRET", "secret")
    assert verify_promptpay_callback(b'body', "WRONG") is False


def test_verify_callback_no_secret(monkeypatch):
    monkeypatch.delenv("PROMPTPAY_WEBHOOK_SECRET", raising=False)
    assert verify_promptpay_callback(b'body', "sig") is False


def test_verify_callback_no_signature():
    assert verify_promptpay_callback(b'body', "") is False


# ── callback processing ────────────────────────────────────────────────────

async def _create_pending_order(db: AsyncSession, amount_cents=19950,
                                 platform="promptpay", platform_order_id="PP-001") -> Order:
    product = Product(name="Test", slug="pp-test", price_cents=amount_cents,
                      status=ProductStatus.PUBLISHED)
    db.add(product)
    await db.commit()
    from graxia.packages.revenue_os.services.order_service import OrderService
    order = await OrderService.create_order(
        db, platform=platform, platform_order_id=platform_order_id,
        customer_email="buyer@example.com", product_id=product.id,
        amount_cents=amount_cents,
    )
    # Reset to PENDING so callback can match it (create_order sets PROCESSING)
    order.status = OrderStatus.PENDING
    await db.commit()
    return order


@pytest.mark.asyncio
async def test_callback_no_callback_id(db_session: AsyncSession):
    result = await handle_promptpay_callback(db_session, {})
    assert result["processed"] is False
    assert result["reason"] == "no_callback_id"


@pytest.mark.asyncio
async def test_callback_duplicate_idempotent(db_session: AsyncSession, monkeypatch):
    """Same callback_id processed twice → second time is a no-op."""
    order = await _create_pending_order(db_session)

    # Insert a prior webhook event
    db_session.add(WebhookEvent(
        provider="promptpay", event_id="cb-dup",
        event_type="payment_confirmed", payload={},
        processed=True,
    ))
    await db_session.commit()

    body = {"callback_id": "cb-dup", "transaction_id": "txn-dup",
            "amount_thb": 199.50, "status": "success"}
    result = await handle_promptpay_callback(db_session, body)
    assert result["processed"] is False
    assert result["reason"] == "duplicate"


@pytest.mark.asyncio
async def test_callback_status_not_success(db_session: AsyncSession, monkeypatch):
    body = {"callback_id": "cb-pending", "status": "pending", "amount_thb": 100}
    result = await handle_promptpay_callback(db_session, body)
    assert result["processed"] is False
    assert "status_not_success" in result["reason"]


@pytest.mark.asyncio
async def test_callback_matches_by_order_id(db_session: AsyncSession, monkeypatch):
    """Payment confirmed with order_id → matches pending order → books CHARGE."""
    order = await _create_pending_order(db_session, platform="promptpay",
                                         platform_order_id="PP-MATCH-1")

    body = {
        "callback_id": "cb-match-1",
        "transaction_id": "txn-match-1",
        "order_id": "PP-MATCH-1",
        "amount_thb": 199.50,
        "status": "success",
        "paid_at": "2026-08-28T10:30:00Z",
    }
    result = await handle_promptpay_callback(db_session, body)

    assert result["processed"] is True
    assert result["matched"] is True
    assert result["order_id"] == str(order.id)
    assert result["status"] == "paid"

    # Order should now be PAID
    await db_session.refresh(order)
    assert order.status == OrderStatus.PAID

    # Ledger entry should exist — order creation adds one CHARGE, callback adds another
    from sqlalchemy import select
    entries = (await db_session.execute(
        select(LedgerEntry).where(LedgerEntry.order_id == order.id)
    )).scalars().all()
    charges = [e for e in entries if e.entry_type == LedgerEntryType.CHARGE]
    assert len(charges) >= 1
    # The callback's CHARGE has the promptpay_callback_id in metadata
    callback_charges = [e for e in charges if e.metadata_ and e.metadata_.get("promptpay_callback_id") == "cb-match-1"]
    assert len(callback_charges) == 1
    assert callback_charges[0].amount_cents == 19950


@pytest.mark.asyncio
async def test_callback_matches_by_amount_fallback(db_session: AsyncSession, monkeypatch):
    """When order_id is missing, falls back to matching by amount."""
    order = await _create_pending_order(db_session, amount_cents=5000,
                                         platform="promptpay",
                                         platform_order_id="PP-AMT-1")

    body = {
        "callback_id": "cb-amt-1",
        "transaction_id": "txn-amt-1",
        "amount_thb": 50.00,
        "status": "success",
    }
    result = await handle_promptpay_callback(db_session, body)

    assert result["matched"] is True
    await db_session.refresh(order)
    assert order.status == OrderStatus.PAID

    # Verify the callback's CHARGE entry exists
    from sqlalchemy import select
    entries = (await db_session.execute(
        select(LedgerEntry).where(LedgerEntry.order_id == order.id)
    )).scalars().all()
    callback_charges = [e for e in entries
                        if e.entry_type == LedgerEntryType.CHARGE
                        and e.metadata_ and e.metadata_.get("promptpay_callback_id") == "cb-amt-1"]
    assert len(callback_charges) == 1


@pytest.mark.asyncio
async def test_callback_no_matching_order(db_session: AsyncSession, monkeypatch):
    """No matching order → processed but not matched."""
    body = {
        "callback_id": "cb-no-match",
        "transaction_id": "txn-no-match",
        "order_id": "NONEXISTENT",
        "amount_thb": 999.99,
        "status": "success",
    }
    result = await handle_promptpay_callback(db_session, body)
    assert result["processed"] is True
    assert result["matched"] is False
    assert result["reason"] == "no_matching_order"


@pytest.mark.asyncio
async def test_callback_already_charged_idempotent(db_session: AsyncSession, monkeypatch):
    """Same callback idempotently skipped — WebhookEvent dedup catches duplicates."""
    order = await _create_pending_order(db_session, platform="promptpay",
                                         platform_order_id="PP-IDEM-1")

    body = {
        "callback_id": "cb-idem-1",
        "transaction_id": "txn-idem-1",
        "order_id": "PP-IDEM-1",
        "amount_thb": 199.50,
        "status": "success",
    }
    # Process once — succeeds
    result1 = await handle_promptpay_callback(db_session, body)
    assert result1["matched"] is True
    assert result1["processed"] is True

    # Process again with same callback_id → WebhookEvent dedup catches it
    result2 = await handle_promptpay_callback(db_session, body)
    assert result2["reason"] == "duplicate"

    # Verify only one callback CHARGE was created
    from sqlalchemy import select
    entries = (await db_session.execute(
        select(LedgerEntry).where(LedgerEntry.order_id == order.id)
    )).scalars().all()
    callback_charges = [e for e in entries
                        if e.entry_type == LedgerEntryType.CHARGE
                        and e.metadata_ and e.metadata_.get("promptpay_callback_id") == "cb-idem-1"]
    assert len(callback_charges) == 1


@pytest.mark.asyncio
async def test_callback_records_webhook_event(db_session: AsyncSession, monkeypatch):
    """Callback creates a WebhookEvent record for audit."""
    order = await _create_pending_order(db_session, platform="promptpay",
                                         platform_order_id="PP-EVT-1")

    body = {
        "callback_id": "cb-evt-1",
        "transaction_id": "txn-evt-1",
        "order_id": "PP-EVT-1",
        "amount_thb": 199.50,
        "status": "success",
    }
    await handle_promptpay_callback(db_session, body)

    from sqlalchemy import select
    event = (await db_session.execute(
        select(WebhookEvent).where(WebhookEvent.event_id == "cb-evt-1")
    )).scalar_one()
    assert event.provider == "promptpay"
    assert event.processed is True
    assert event.processed_at is not None
