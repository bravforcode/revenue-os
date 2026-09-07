"""
api/sea/payments.py — Phase 5 mock-friendly Stripe webhook for SEA diagnostics.

The general Stripe webhook (api/webhooks.py) is for the global billing
flow. This endpoint is a SEPARATE mount scoped to the SEA proof-to-profit
surface: it receives checkout.session.completed events, runs the
1-channel-per-quarter quota check, and enqueues a paid diagnostic
(DiagnosticQueue.enqueue) when accepted.

Mock mode (STRIPE_WEBHOOK_SECRET unset): the endpoint accepts a JSON
body without signature verification, so the full Phase 5 test suite
runs against the dev DB without exposing real Stripe keys. When the
secret is set, the endpoint enforces the standard
Stripe-Signature HMAC-SHA256 verification (per Stripe's published
algorithm).
"""
from __future__ import annotations

import hashlib
import hmac
import os
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.db import get_db
    from revenue_os.services.sea.payment_quota import (
        CalendarQuarter,
        PaymentEvent,
        PaymentQuotaTracker,
        QuotaExceeded,
    )
except Exception:  # non-pytest execution context
    from db import get_db
    from services.sea.payment_quota import (
        CalendarQuarter,
        PaymentEvent,
        PaymentQuotaTracker,
        QuotaExceeded,
    )


# Router scope: this endpoint lives under /api/sea/payments (mounted
# by api/main.py with prefix /api/sea). The single /stripe-webhook
# path is the only entry point for Stripe (mirrors the general webhook).
router = APIRouter(prefix="/payments", tags=["sea-payments"])


# Process-singleton quota tracker. In production this should be a
# dependency-injected instance bound to app.state so tests can swap it.
_quota = PaymentQuotaTracker()


def get_quota_tracker() -> PaymentQuotaTracker:
    """FastAPI dependency: returns the process-singleton tracker."""
    return _quota


def verify_stripe_signature(
    payload: bytes, signature_header: str | None, secret: str,
) -> bool:
    """Standard Stripe-Signature verification (HMAC-SHA256, base64).

    Stripe's header format is:
        t=<unix_ts>,v1=<hex_hmac_sha256(t + "." + raw_body)>

    For Phase 5 mock mode (empty secret OR a placeholder like
    "whsec_xxx"), the function returns True so the dev DB can be
    exercised without real Stripe credentials. A non-placeholder
    secret enforces the standard HMAC-SHA256 comparison.
    """
    if not secret or secret.strip().lower() in {"whsec_xxx", "whsec_test", "placeholder"}:
        return True
    if not signature_header:
        return False
    parts = dict(p.split("=", 1) for p in signature_header.split(",") if "=" in p)
    timestamp = parts.get("t", "")
    expected_v1 = parts.get("v1", "")
    if not (timestamp and expected_v1):
        return False
    signed_payload = f"{timestamp}.{payload.decode()}".encode()
    mac = hmac.new(secret.encode(), signed_payload, hashlib.sha256)
    if not hmac.compare_digest(mac.hexdigest(), expected_v1):
        return False
    # Optional: 5-min timestamp tolerance (Stripe default).
    try:
        ts_int = int(timestamp)
    except ValueError:
        return False
    return abs(time.time() - ts_int) <= 300


class StripeCheckoutCompleted(BaseModel):
    """Minimal projection of checkout.session.completed relevant to SEA."""
    id: str
    customer_email: str
    amount_total: int  # minor units (e.g. cents)
    currency: str
    metadata: dict[str, Any] = {}


class SeaPaymentAccepted(BaseModel):
    accepted: bool
    batch_id: str | None = None
    reason: str | None = None
    quarter: str
    channels_used: list[str]


class CheckoutRequest(BaseModel):
    """Create a real Stripe Checkout Session for a SEA tier.

    Amounts ALWAYS come from services/sea/pricing.py:TIERS — the client
    never supplies a money field (trusting client amounts is how you
    sell a ฿59,000 retainer for ฿1).
    """
    tier: str  # diagnostic | pilot | retainer
    tenant_id: str
    channel: str
    success_url: str
    cancel_url: str
    billing_cycle: str = "monthly"  # monthly | annual (17% off)


class CheckoutCreated(BaseModel):
    url: str
    session_id: str
    tier: str
    billing_cycle: str
    amount_minor: int
    currency: str


@router.post("/stripe-webhook", response_model=SeaPaymentAccepted)
async def stripe_webhook(
    request: Request,
    stripe_signature: str | None = Header(None, alias="Stripe-Signature"),
    quota: PaymentQuotaTracker = Depends(get_quota_tracker),
    db: AsyncSession = Depends(get_db),
) -> SeaPaymentAccepted:
    """Receive a Stripe checkout.session.completed event for SEA.

    Flow:
      1. Read raw body + Stripe-Signature header.
      2. Verify signature (skipped in mock mode).
      3. Parse metadata.tenant_id + metadata.channel; reject if missing.
      4. Run quota check (1 channel per quarter per tenant).
      5. Enqueue a paid diagnostic (DiagnosticQueue.enqueue).
    """
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
    payload = await request.body()
    if not verify_stripe_signature(payload, stripe_signature, secret):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid Stripe-Signature",
        )

    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid JSON payload: {exc}",
        ) from exc

    event_type = body.get("type", "")
    if event_type != "checkout.session.completed":
        # Ignore other event types (Phase 5 only handles checkout).
        return SeaPaymentAccepted(
            accepted=True,  # ack so Stripe doesn't retry
            reason=f"ignored event_type={event_type!r}",
            quarter="",
            channels_used=[],
        )

    obj = body.get("data", {}).get("object", {})
    tenant_id = (obj.get("metadata") or {}).get("tenant_id", "").strip()
    channel = (obj.get("metadata") or {}).get("channel", "").strip()
    if not tenant_id or not channel:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="missing metadata.tenant_id or metadata.channel",
        )
    paid_at = datetime.now(tz=UTC)
    quarter = CalendarQuarter.from_date(paid_at)
    event = PaymentEvent(
        tenant_id=tenant_id,
        channel=channel,
        amount_minor=int(obj.get("amount_total", 0)),
        currency=str(obj.get("currency", "")).upper() or "USD",
        paid_at=paid_at,
        stripe_session_id=str(obj.get("id", "")),
    )
    session_id = str(obj.get("id", ""))
    if session_id and not quota.claim_session(session_id):
        return SeaPaymentAccepted(
            accepted=True,
            batch_id=None,
            reason=f"already_processed session_id={session_id!r}",
            quarter=str(quarter),
            channels_used=sorted(quota.channels_used(tenant_id, quarter, paid_at)),
        )

    try:
        quota.record_payment(event)
    except QuotaExceeded as exc:
        # Return 200 (ack) but accepted=False so the dashboard can
        # show a refund instruction. Stripe will not retry.
        # Release the claim: a later legitimate retry must be able
        # to re-attempt (else replay would flip to accepted=True).
        if session_id:
            quota.unclaim_session(session_id)
        return SeaPaymentAccepted(
            accepted=False,
            reason=str(exc),
            quarter=str(quarter),
            channels_used=sorted(quota.channels_used(tenant_id, quarter, paid_at)),
        )
    # (Session already claimed above; the claim doubles as the
    # seen-marker, so no separate mark call is needed.)

    # DiagnosticQueue.enqueue: signature is enqueue(self, db, *, tenant_id,
    # source_system, external_order_key, rows, schema_version="v1",
    # requester="system"). The channel is preserved as source_system so the
    # downstream worker can decide which import adapter to invoke; rows is a
    # single-row payload carrying the Stripe session metadata (this is the
    # proof-to-profit surface, not a real order import).
    # Note: DiagnosticQueue() takes no db; the session is passed to .enqueue
    # as the second positional arg (same pattern as api/sea/diagnostics.py).
    batch_id: str | None = None
    enqueue_error: str | None = None
    proof_row: list[dict] = [
        {
            "channel": channel,
            "amount_minor": event.amount_minor,
            "currency": event.currency,
            "paid_at": event.paid_at.isoformat(),
            "stripe_session_id": event.stripe_session_id,
        }
    ]
    try:
        from revenue_os.services.sea.diagnostic_queue import (
            DiagnosticQueue,
            EnqueueResult,
        )
        result: EnqueueResult = await DiagnosticQueue().enqueue(
            db,
            tenant_id=tenant_id,
            source_system=channel,
            external_order_key=event.stripe_session_id,
            rows=proof_row,
            requester="stripe_webhook",
        )
        batch_id = result.batch_id
    except ImportError:
        # diagnostic_queue unavailable in this execution context; skip.
        batch_id = None
    except Exception as exc:
        # DiagnosticQueue exists but the enqueue failed (e.g. kill switch,
        # kill_policy, IdempotencyCollision). Release the claim so a manual
        # re-POST can re-attempt instead of hitting already_processed;
        # surface the failure in reason. We still ack Stripe; the
        # diagnostic flow can be retried manually.
        if session_id:
            quota.unclaim_session(session_id)
        batch_id = None
        enqueue_error = f"enqueue_failed: {exc}"

    return SeaPaymentAccepted(
        accepted=True,
        batch_id=batch_id,
        reason=enqueue_error,
        quarter=str(quarter),
        channels_used=sorted(quota.channels_used(tenant_id, quarter, paid_at)),
    )


@router.post("/checkout", response_model=CheckoutCreated)
async def create_checkout(
    body: CheckoutRequest,
) -> CheckoutCreated:
    """Create a REAL Stripe Checkout Session (live money-in entry point).

    Flow:
      1. Validate tier + billing_cycle against pricing.TIERS (400 otherwise).
      2. Compute amount server-side (THB minor units = satang).
      3. Create the session via stripe_sdk (requires a REAL
         STRIPE_SECRET_KEY — sk_test_* or sk_live_*, not the Phase 5
         placeholder). Without it: 503 with setup instructions, NEVER
         a fake URL.
      4. Stripe redirects the buyer to success_url after payment, then
         POSTs checkout.session.completed to /stripe-webhook, which
         verifies the signature, checks quota, and enqueues the
         diagnostic. The metadata below is what the webhook reads —
         tenant_id + channel are REQUIRED there.

    Auth: intentionally public (no JWT) — the marketing site's Pay
    button calls this before the buyer has an account. Abuse surface
    is limited: it only creates Stripe sessions (no DB writes, no
    quota consumption); Stripe's own rate limits + dashboard alerts
    apply. Revisit with a CAPTCHA/rate-limit if abused.
    """
    from revenue_os.services.sea.pricing import TIERS, annual_price

    tier = (body.tier or "").strip().lower()
    if tier not in TIERS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"unknown tier {body.tier!r}; expected one of {sorted(TIERS)}",
        )
    cycle = (body.billing_cycle or "monthly").strip().lower()
    if cycle not in {"monthly", "annual"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"unknown billing_cycle {body.billing_cycle!r}; expected monthly|annual",
        )
    tenant_id = (body.tenant_id or "").strip()
    channel = (body.channel or "").strip()
    if not tenant_id or not channel:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="tenant_id and channel are required (the webhook routes on them)",
        )
    for name, url in (("success_url", body.success_url), ("cancel_url", body.cancel_url)):
        if not (url or "").startswith("https://"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"{name} must be an https:// URL (Stripe requirement)",
            )

    monthly = TIERS[tier]
    amount_thb = monthly if cycle == "monthly" else annual_price(monthly)
    amount_minor = int(amount_thb * 100)  # THB satang

    try:
        from revenue_os.services.sea.stripe_sdk import (
            StripeMisconfigured,
            create_checkout_session,
        )
    except ImportError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Stripe SDK module unavailable; cannot accept live payments",
        ) from exc

    try:
        session = create_checkout_session(
            amount_total=amount_minor,
            currency="thb",
            success_url=body.success_url,
            cancel_url=body.cancel_url,
            metadata={
                "tenant_id": tenant_id,
                "channel": channel,
                "tier": tier,
                "billing_cycle": cycle,
            },
        )
    except StripeMisconfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "live payments not configured: set STRIPE_SECRET_KEY to a real "
                f"sk_test_* or sk_live_* key and install the `stripe` package. ({exc})"
            ),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Stripe session creation failed: {exc}",
        ) from exc

    url = session.get("url", "") if isinstance(session, dict) else getattr(session, "url", "")
    session_id = session.get("id", "") if isinstance(session, dict) else getattr(session, "id", "")
    if not url or not session_id:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Stripe returned a session without url/id; cannot redirect buyer",
        )
    return CheckoutCreated(
        url=url,
        session_id=session_id,
        tier=tier,
        billing_cycle=cycle,
        amount_minor=amount_minor,
        currency="THB",
    )


__all__ = [
    "router",
    "verify_stripe_signature",
    "StripeCheckoutCompleted",
    "SeaPaymentAccepted",
    "CheckoutRequest",
    "CheckoutCreated",
    "create_checkout",
]
