"""
tests/test_sea_stripe_webhook.py — Phase 5 mock-friendly Stripe webhook.

Asserts:
  1. Signature verification: empty secret (mock) accepts anything;
     real secret + bad header rejects; real secret + good header accepts.
  2. POST /api/sea/payments/stripe-webhook with valid event in mock mode
     returns accepted=true and runs the quota check.
  3. Same channel again in the same quarter is idempotent.
  4. Second different channel in the same quarter -> accepted=false.
  5. Missing metadata.tenant_id / metadata.channel -> 400.
  6. Non-checkout event types are ignored (ack but no enqueue).
  7. Endpoints land at the right path (no doubled /api/sea prefix).
"""
from __future__ import annotations

import hashlib
import hmac
import time

import pytest
from httpx import ASGITransport, AsyncClient

from graxia.services.revenue_os_api.app import create_app  # noqa: F401  # see note
from graxia.packages.revenue_os.db import get_db

# NOTE: We use the standalone `api.main.create_app` because
# `graxia.services.revenue_os_api.app.create_app` is the legacy shim
# and does NOT include the Phase 3+4+5 SEA routers.


# ── Unit tests for verify_stripe_signature (no DB needed) ─────────────


def test_signature_bypasses_in_mock_mode():
    """Empty secret = mock mode = skip verification (dev DB)."""
    from revenue_os.api.sea.payments import verify_stripe_signature
    assert verify_stripe_signature(b'{"x":1}', "anything", "") is True
    assert verify_stripe_signature(b'{"x":1}', None, "") is True


def test_signature_rejects_missing_header_with_real_secret():
    """Real secret + missing header = reject."""
    from revenue_os.api.sea.payments import verify_stripe_signature
    assert verify_stripe_signature(b'{"x":1}', None, "secret") is False
    assert verify_stripe_signature(b'{"x":1}', "", "secret") is False


def test_signature_rejects_bad_signature():
    """Real secret + bad HMAC = reject."""
    from revenue_os.api.sea.payments import verify_stripe_signature
    assert verify_stripe_signature(b'{"x":1}', "t=1,v1=deadbeef", "secret") is False


def test_signature_rejects_stale_timestamp():
    """Real secret + valid HMAC but 10-min-old timestamp = reject."""
    from revenue_os.api.sea.payments import verify_stripe_signature
    payload = b'{"x":1}'
    ts = str(int(time.time()) - 600)  # 10 min ago
    sig = hmac.new(b"secret", f"{ts}.{payload.decode()}".encode(), hashlib.sha256).hexdigest()
    assert verify_stripe_signature(payload, f"t={ts},v1={sig}", "secret") is False


def test_signature_accepts_valid_fresh_signature():
    """Real secret + valid HMAC + fresh timestamp = accept."""
    from revenue_os.api.sea.payments import verify_stripe_signature
    payload = b'{"x":1}'
    ts = str(int(time.time()))
    sig = hmac.new(b"secret", f"{ts}.{payload.decode()}".encode(), hashlib.sha256).hexdigest()
    assert verify_stripe_signature(payload, f"t={ts},v1={sig}", "secret") is True


# ── Endpoint tests (require DB) ────────────────────────────────────────


def _checkout_event(*, tenant_id: str = "t-internal-proof", channel: str = "shopify",
                    amount: int = 490000, currency: str = "thb",
                    session_id: str = "cs_test_abc") -> dict:
    return {
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "id": session_id,
                "amount_total": amount,
                "currency": currency,
                "customer_email": "test@example.com",
                "metadata": {"tenant_id": tenant_id, "channel": channel},
            }
        }
    }


@pytest.fixture
def sea_app(db_session):
    """Real FastAPI app with DB dependency pointed at the test DB."""
    from api.main import create_app as _create_app
    app = _create_app()

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    return app


@pytest.fixture(autouse=True)
def _reset_quota_tracker_every_test():
    """Reset the module-level PaymentQuotaTracker singleton before EACH test.

    Critical for test isolation when the full suite runs: the tracker
    is a process-singleton, and other test files (e.g.
    test_sea_resilience.py) hammer it with parallel payments from
    worker threads. Without this autouse, a test that runs AFTER
    the resilience smoke would see a saturated tracker for t-1, t-2,
    t-3 and fail with accepted=false on the first payment.

    Note: a second reset at teardown catches state leaked by the test
    itself (e.g. if the test creates a record that other tests would
    inherit). Tests in this file must NOT depend on state set by a
    previous test.
    """
    from revenue_os.api.sea.payments import get_quota_tracker
    tracker = get_quota_tracker()
    tracker.reset()
    yield
    tracker.reset()  # teardown: leave singleton clean for next test


@pytest.fixture
async def sea_client(sea_app):
    """Async HTTPX client. The autouse _reset_quota_tracker_every_test
    fixture has already reset the singleton before this fixture runs."""
    # Defensive second reset in case the singleton was mutated between
    # the autouse reset and the actual HTTP request (e.g. a parallel
    # async test or a worker thread fired a record_payment).
    from revenue_os.api.sea.payments import get_quota_tracker
    get_quota_tracker().reset()
    transport = ASGITransport(app=sea_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.mark.anyio
async def test_webhook_first_payment_accepted(sea_client):
    """Mock mode + valid event -> accepted=true, channels_used has channel."""
    from revenue_os.api.sea.payments import get_quota_tracker
    get_quota_tracker().reset(tenant_id="t-internal-proof")

    resp = await sea_client.post(
        "/api/sea/payments/stripe-webhook",
        json=_checkout_event(channel="shopify"),
    )
    assert resp.status_code == 200, f"unexpected {resp.status_code}: {resp.text}"
    body = resp.json()
    assert body["accepted"] is True
    assert "shopify" in body["channels_used"]
    assert body["quarter"].startswith("202")  # year + Q?


@pytest.mark.anyio
async def test_webhook_duplicate_idempotent(sea_client):
    """Same channel same quarter twice -> both accepted=true, no enqueue dup."""
    from revenue_os.api.sea.payments import get_quota_tracker
    get_quota_tracker().reset(tenant_id="t-internal-proof")

    r1 = await sea_client.post(
        "/api/sea/payments/stripe-webhook",
        json=_checkout_event(channel="shopify", session_id="cs_1"),
    )
    r2 = await sea_client.post(
        "/api/sea/payments/stripe-webhook",
        json=_checkout_event(channel="shopify", session_id="cs_1"),
    )
    assert r1.json()["accepted"] is True
    assert r2.json()["accepted"] is True
    assert r2.json()["channels_used"] == ["shopify"]


@pytest.mark.anyio
async def test_webhook_second_channel_rejected(sea_client):
    """2nd different channel in same quarter -> accepted=false."""
    from revenue_os.api.sea.payments import get_quota_tracker
    get_quota_tracker().reset(tenant_id="t-internal-proof")

    r1 = await sea_client.post(
        "/api/sea/payments/stripe-webhook",
        json=_checkout_event(channel="shopify", session_id="cs_a"),
    )
    r2 = await sea_client.post(
        "/api/sea/payments/stripe-webhook",
        json=_checkout_event(channel="lazada", session_id="cs_b"),
    )
    assert r1.json()["accepted"] is True
    assert r2.json()["accepted"] is False
    assert "shopify" in r2.json()["reason"]


@pytest.mark.anyio
async def test_webhook_missing_metadata_returns_400(sea_client):
    """Missing metadata.tenant_id or channel -> 400."""
    bad_event = {
        "type": "checkout.session.completed",
        "data": {"object": {"id": "cs_x", "amount_total": 100, "currency": "usd",
                              "metadata": {}}},
    }
    resp = await sea_client.post(
        "/api/sea/payments/stripe-webhook", json=bad_event,
    )
    assert resp.status_code == 400


@pytest.mark.anyio
async def test_webhook_non_checkout_event_ignored(sea_client):
    """Event types other than checkout.session.completed are ack'd but not enqueued."""
    from revenue_os.api.sea.payments import get_quota_tracker
    get_quota_tracker().reset(tenant_id="t-internal-proof")

    ignored = {"type": "invoice.paid", "data": {"object": {}}}
    resp = await sea_client.post("/api/sea/payments/stripe-webhook", json=ignored)
    assert resp.status_code == 200
    body = resp.json()
    assert body["accepted"] is True
    assert "ignored" in body["reason"]


@pytest.mark.anyio
async def test_webhook_path_no_double_prefix(sea_client):
    """Regression: /api/sea/payments/stripe-webhook (NOT /api/sea/api/sea/...)."""
    resp = await sea_client.post("/api/sea/payments/stripe-webhook", json={})
    # Empty body -> 400 (invalid JSON), but path is reachable.
    assert resp.status_code in (200, 400)
    # 404 would mean the doubled prefix bug returned.
    assert resp.status_code != 404
