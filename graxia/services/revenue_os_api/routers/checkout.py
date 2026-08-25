"""
Standalone shim for graxia.services.revenue_os_api.routers.checkout

Implements minimal create_checkout_session + stripe_checkout needed to satisfy
tests/test_checkout.py, test_e2e_subscription_flow.py, test_kill_switch.py.

Behavior derived from test expectations:
- Lookup product by id, 404 if not found, 400 if not PUBLISHED
- Call stripe_checkout.create with amount/currency from DB, metadata product_id
- Return CheckoutSessionResponse with session_id and checkout_url
"""
import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Header, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.db import get_db

router = APIRouter()

# Stripe-style signature freshness window (seconds) — replay protection on top of
# event-id idempotency.
SIGNATURE_MAX_AGE_SECONDS = 300

# Local imports deferred to function to avoid import-time failures; models/enums resolved via graxia path shim

# Stripe checkout port — tests monkeypatch this object's .create
try:
    import stripe

    stripe_checkout = stripe.checkout.Session  # type: ignore
except ImportError:
    # Fallback dummy if stripe not installed — tests mock it
    class _DummyStripeCheckout:
        def create(self, **kwargs):
            raise RuntimeError("stripe not installed; mock stripe_checkout.create in tests")

    stripe_checkout = _DummyStripeCheckout()  # type: ignore


async def create_checkout_session(payload, db: AsyncSession):
    """
    Create Stripe Checkout session for a published product.

    Tests provide CheckoutSessionCreate with product_id, customer_email, success_url, cancel_url.
    """
    # Lazy import via graxia path shim — bare `import models` fails (models.py uses relative imports)
    from graxia.packages.revenue_os.models import Product as _Product
    from graxia.packages.revenue_os.schemas import CheckoutSessionResponse as _Resp
    from graxia.packages.revenue_os.enums import ProductStatus as _PS

    product_id = payload.product_id
    result = await db.execute(select(_Product).where(_Product.id == product_id))
    product = result.scalar_one_or_none()
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    if product.status != _PS.PUBLISHED:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Product not published")

    # Money kill switch (fail-closed): active switch blocks checkout with 503
    from graxia.packages.revenue_os.services.kill_switch import (
        MoneyKillSwitchError,
        ensure_money_ops_allowed,
    )

    try:
        ensure_money_ops_allowed()
    except MoneyKillSwitchError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        )

    mode = getattr(payload, "mode", "payment")

    # Free/lead-magnet products must not reach Stripe (contract: 400 pre-charge)
    if not getattr(product, "price_cents", 0):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Product has no price configured",
        )

    # Prefer a pre-created Stripe Price when the product has one
    if getattr(product, "stripe_price_id", None):
        line_item = {"price": product.stripe_price_id, "quantity": 1}
    else:
        price_data = {
            "currency": (product.currency.lower() if hasattr(product, "currency") else "thb"),
            "unit_amount": product.price_cents,
            "product_data": {"name": product.name},
        }
        if mode == "subscription":
            price_data["recurring"] = {"interval": "month"}
        line_item = {"price_data": price_data, "quantity": 1}

    stripe_payload = {
        "line_items": [line_item],
        "mode": mode,
        "customer_email": payload.customer_email,
        "success_url": payload.success_url,
        "cancel_url": payload.cancel_url,
        "metadata": {"product_id": str(product.id), "mode": mode},
    }

    try:
        session = stripe_checkout.create(**stripe_payload)
    except HTTPException:
        raise
    except Exception:
        # Upstream Stripe failure must surface as 502, not a raw SDK exception
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Stripe checkout session creation failed",
        )

    # stripe returns object with id and url
    session_id = getattr(session, "id", None) or getattr(session, "session_id", "")
    checkout_url = getattr(session, "url", None) or getattr(session, "checkout_url", "") or f"https://checkout.stripe.com/c/pay/{session_id}"

    return _Resp(session_id=session_id, checkout_url=checkout_url)


# ── Bridge webhook receiver (legacy funnel → Revenue OS) ─────────────
# Contract defined by tests/test_bridge_receives_webhook.py:
#   1. valid Stripe-style HMAC  -> 200 {"status":"success"}, Order PAID, DeliveryEvent QUEUED
#   2. duplicate event id       -> 200 {"status":"duplicate"}, still exactly 1 order
#   3. wrong secret             -> 400 detail contains "Invalid" BEFORE any DB write
#   4. missing header           -> 400 detail contains "signature"


def _verify_bridge_signature(raw_body: bytes, signature_header: str | None) -> None:
    """Stripe-style HMAC: t=<ts>,v1=<hex(hmac_sha256(secret, "{ts}.{body}"))>."""
    secret = os.getenv("STRIPE_WEBHOOK_SECRET")
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Stripe webhook secret not configured",
        )
    if not signature_header:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing stripe-signature header",
        )
    parts = {}
    for chunk in signature_header.split(","):
        if "=" in chunk:
            k, v = chunk.split("=", 1)
            # Stripe semantics: first value wins (key rotation puts newest last)
            parts.setdefault(k.strip(), v.strip())
    ts, v1 = parts.get("t"), parts.get("v1")
    if not ts or not v1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature format",
        )
    try:
        ts_int = int(ts)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature timestamp",
        )
    if abs(datetime.now(timezone.utc).timestamp() - ts_int) > SIGNATURE_MAX_AGE_SECONDS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature age",
        )
    expected = hmac.new(secret.encode(), f"{ts}.".encode() + raw_body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, v1):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid signature",
        )


@router.post("/stripe-webhook")
async def stripe_webhook(
    request: Request,
    stripe_signature: str | None = Header(None, alias="Stripe-Signature"),
    db: AsyncSession = Depends(get_db),
):
    """
    Receive checkout.session.completed forwarded by the legacy-funnel bridge.

    Idempotent on (platform, platform_event_id); records a WebhookEvent receipt,
    then delegates order creation to WebhookProcessor (which is itself idempotent
    on (platform, platform_order_id)).
    """
    from graxia.packages.revenue_os.models import WebhookEvent as _WH
    from graxia.packages.revenue_os.services.webhook_processor import WebhookProcessor as _WP

    raw_body = await request.body()
    _verify_bridge_signature(raw_body, stripe_signature)

    try:
        event = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload",
        )
    if not isinstance(event, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid event payload",
        )

    event_id = event.get("id")
    event_type = event.get("type")
    if not event_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Missing event id",
        )

    # Event-level idempotency (Stripe retries / bridge double-send).
    # Rows in status="error" do NOT count as duplicates — the payload failed
    # processing, so a retry should be attempted again.
    existing = await db.execute(
        select(_WH).where(
            _WH.platform == "stripe",
            _WH.platform_event_id == event_id,
            _WH.status != "error",
        )
    )
    if existing.scalar_one_or_none():
        return {"status": "duplicate"}

    receipt = _WH(
        provider="stripe",
        event_id=event_id,
        platform="stripe",
        platform_event_id=event_id,
        event_type=event_type,
        status="received",
        processed=False,
        payload=event,
    )
    db.add(receipt)
    try:
        await db.flush()
    except IntegrityError:
        # Concurrent delivery of the same event lost the insert race — the
        # winner processes it; we report duplicate.
        await db.rollback()
        return {"status": "duplicate"}

    if event_type != "checkout.session.completed":
        receipt.processed = True
        receipt.status = "ignored"
        await db.commit()
        return {"status": "ignored", "event_type": event_type}

    try:
        order = await _WP.process_stripe_checkout_completed(
            (event.get("data") or {}).get("object") or {}, db
        )
    except ValueError as exc:
        # Roll back partial processor writes, then persist a durable error
        # receipt so the failure is auditable (dedupe excludes status="error").
        await db.rollback()
        db.add(
            _WH(
                provider="stripe",
                event_id=event_id,
                platform="stripe",
                platform_event_id=event_id,
                event_type=event_type,
                status="error",
                processed=False,
                payload=event,
                processing_error=str(exc),
            )
        )
        await db.commit()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    receipt.processed = True
    receipt.status = "processed"
    receipt.processed_at = datetime.now(timezone.utc)
    await db.commit()

    if order is None:
        # Processor found the order already exists — same delivery semantics as duplicate
        return {"status": "duplicate"}
    return {"status": "success"}
