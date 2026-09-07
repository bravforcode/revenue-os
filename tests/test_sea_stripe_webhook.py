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
import json
import re
import time

import pytest
from graxia.packages.revenue_os.db import get_db
from httpx import ASGITransport, AsyncClient

from graxia.services.revenue_os_api.app import create_app  # noqa: F401  # see note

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


# NOTE: The conftest-level `_reset_sea_singletons` autouse fixture
# already resets PaymentQuotaTracker before every test. A second
# local autouse here would be redundant.


@pytest.fixture
async def sea_client(sea_app):
    """Async HTTPX client. The conftest autouse has already reset
    the singleton before this fixture runs."""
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


# ── Task 2: Stripe session-id idempotency (DB-FREE by construction) ────


def test_session_guard_unit():
    """Pure tracker session guard: mark -> seen; unknown -> unseen; reset clears."""
    from revenue_os.services.sea.payment_quota import PaymentQuotaTracker

    tracker = PaymentQuotaTracker()
    assert tracker.has_seen_session("cs_new_123") is False
    tracker.mark_session_seen("cs_new_123")
    assert tracker.has_seen_session("cs_new_123") is True
    assert tracker.has_seen_session("cs_other") is False
    tracker.reset()
    assert tracker.has_seen_session("cs_new_123") is False


@pytest.mark.anyio
async def test_replay_same_session_id_is_idempotent(monkeypatch):
    """Same checkout session posted twice -> 2nd is already_processed, enqueue once.

    DB-FREE by construction: no db_session fixture; get_db is overridden with
    a dummy and DiagnosticQueue is faked (the real enqueue call in
    api/sea/payments.py has mismatched args and always TypeErrors to
    batch_id=None -- left alone per brief, documented as follow-up).
    """
    from httpx import ASGITransport, AsyncClient

    real_secret = "whsec_real_test_123"
    # conftest autouse forces whsec_xxx (mock bypass); override with a REAL secret
    # so the Stripe-Signature path is actually exercised.
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", real_secret)

    # Reset BOTH tracker singletons: api.sea.payments exists under two module
    # identities (revenue_os.* canonical vs graxia.packages.* mounted by
    # api/main.py) because only db/models/enums are pinned. The app routes to
    # the graxia copy; tests historically import the canonical copy.
    from revenue_os.api.sea.payments import (
        get_quota_tracker as _canon_get_tracker,
    )

    _canon_get_tracker().reset()
    try:
        from graxia.packages.revenue_os.api.sea.payments import (
            get_quota_tracker as _shim_get_tracker,
        )

        _shim_get_tracker().reset()
    except Exception:
        _shim_get_tracker = None

    tenant_id = "t-replay-idem"
    session_id = "cs_replay_idem_001"
    try:
        _canon_get_tracker().reset(tenant_id=tenant_id)
    except Exception:
        pass
    if _shim_get_tracker is not None:
        try:
            _shim_get_tracker().reset(tenant_id=tenant_id)
        except Exception:
            pass

    from api.main import create_app as _create_app

    app = _create_app()

    async def _dummy_get_db():
        yield None

    # Override every known get_db identity (db module is pinned so these are
    # the same object, but be exhaustive).
    for _mod_path in (
        "revenue_os.db",
        "graxia.packages.revenue_os.db",
    ):
        try:
            _mod = __import__(_mod_path, fromlist=["get_db"])
            app.dependency_overrides[_mod.get_db] = _dummy_get_db
        except Exception:
            continue
    try:
        import revenue_os.api.sea.payments as _pay_canon

        app.dependency_overrides[_pay_canon.get_db] = _dummy_get_db
    except Exception:
        pass
    try:
        import graxia.packages.revenue_os.api.sea.payments as _pay_shim

        app.dependency_overrides[_pay_shim.get_db] = _dummy_get_db
    except Exception:
        pass

    # Fake DiagnosticQueue: the real call DiagnosticQueue(db).enqueue(
    # tenant_id=..., channel=..., external_order_key=...) mismatches the real
    # signature __init__(self) / enqueue(self, db, *, tenant_id,
    # source_system, external_order_key, rows, ...) and always TypeErrors.
    # Fake both __init__ and enqueue on every known module identity.
    calls = {"n": 0}
    from revenue_os.services.sea.diagnostic_queue import (
        EnqueueResult as _CanonEnqueueResult,
    )

    async def _fake_enqueue(self, *args, **kwargs):
        calls["n"] += 1
        return _CanonEnqueueResult(
            accepted=True,
            batch_id="batch_test_123",
            idempotency_key="test-key",
            reason="enqueued",
            duplicate=False,
        )

    def _fake_init(self, db=None, *args, **kwargs):
        self._pending = []
        self._is_killed = False
        self._recent_margins_pct = []

    _dq_mods = []
    for _dq_path in (
        "revenue_os.services.sea.diagnostic_queue",
        "graxia.packages.revenue_os.services.sea.diagnostic_queue",
        "services.sea.diagnostic_queue",
    ):
        try:
            _dq_mods.append(__import__(_dq_path, fromlist=["DiagnosticQueue"]))
        except Exception:
            continue
    for _m in _dq_mods:
        try:
            monkeypatch.setattr(_m.DiagnosticQueue, "__init__", _fake_init)
        except Exception:
            pass
        try:
            monkeypatch.setattr(_m.DiagnosticQueue, "enqueue", _fake_enqueue)
        except Exception:
            pass

    def _signed_post_kwargs(event: dict):
        raw = json.dumps(event, separators=(",", ":")).encode()
        ts = str(int(time.time()))
        sig = hmac.new(
            real_secret.encode(), f"{ts}.{raw.decode()}".encode(), hashlib.sha256
        ).hexdigest()
        return {
            "content": raw,
            "headers": {
                "Stripe-Signature": f"t={ts},v1={sig}",
                "Content-Type": "application/json",
            },
        }

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        r1 = await client.post(
            "/api/sea/payments/stripe-webhook",
            **_signed_post_kwargs(
                _checkout_event(
                    tenant_id=tenant_id, channel="shopify", session_id=session_id
                )
            ),
        )
        assert r1.status_code == 200, f"first POST unexpected {r1.status_code}: {r1.text}"
        b1 = r1.json()
        assert b1["accepted"] is True
        assert "shopify" in b1["channels_used"]

        r2 = await client.post(
            "/api/sea/payments/stripe-webhook",
            **_signed_post_kwargs(
                _checkout_event(
                    tenant_id=tenant_id, channel="shopify", session_id=session_id
                )
            ),
        )
        assert r2.status_code == 200, f"second POST unexpected {r2.status_code}: {r2.text}"
        b2 = r2.json()
        assert b2["accepted"] is True
        assert "already_processed" in (b2.get("reason") or "")

    # Record path ran once: quota holds exactly one channel; enqueue ran once.
    for _gt in [_canon_get_tracker, _shim_get_tracker]:
        if _gt is None:
            continue
        try:
            used = _gt().channels_used(tenant_id)
        except Exception:
            continue
        # The app's (shim) tracker must hold exactly one channel; the canonical
        # copy is unused by the app and stays empty -- assert only non-empty.
        if used:
            assert used == {"shopify"}
    # At least the mounted tracker advanced; canonical get_quota_tracker may be
    # the unused copy, so check the shim copy when available.
    _active_tracker = (
        _shim_get_tracker if _shim_get_tracker is not None else _canon_get_tracker
    )
    assert _active_tracker().channels_used(tenant_id) == {"shopify"}
    assert calls["n"] == 1


# ── Regression: payments.py:206 enqueue signature MUST match DiagnosticQueue ──
# Pre-existing bug: payments.py called enqueue(tenant_id, channel=..., rows=...)
# when the real signature is enqueue(self, db, *, tenant_id, source_system=...,
# external_order_key=..., rows=...). The mismatched kwargs caused silent
# TypeError → batch_id=None → diagnostic never fired. This test exercises the
# call site directly and asserts the kwargs are correct.


def test_enqueue_call_site_signature():
    """Static + dynamic assertion: the call site passes the contract kwargs.

    Pure introspection — no DB, no FastAPI, no Stripe. Reads the source
    of stripe_webhook and asserts (a) the old bad kwarg `channel=channel`
    is gone and (b) the new kwargs source_system + rows + requester are
    present in the DiagnosticQueue.enqueue call block.
    """
    import inspect

    from revenue_os.api.sea.payments import stripe_webhook

    src = inspect.getsource(stripe_webhook)
    # (a) The old bad call is gone (channel=channel as a kwarg, not in a dict literal).
    bad = re.search(
        r"\.enqueue\([^)]*?channel\s*=\s*channel[^)]*?\)", src, re.S
    )
    assert bad is None, f"old bad enqueue kwarg `channel=channel` still present: {bad.group(0) if bad else ''}"
    # (b) The correct kwargs are present in the enqueue call block.
    import re as _re

    m = _re.search(r"\.enqueue\(([^)]+)\)", src, _re.S)
    assert m is not None, "no DiagnosticQueue.enqueue call found in stripe_webhook"
    block = m.group(1)
    # The db is passed as the 2nd positional arg (right after self).
    assert block.lstrip().startswith("db,"), (
        f"expected `db,` as the 2nd positional arg in enqueue; got {block[:60]!r}"
    )
    assert "tenant_id=tenant_id" in block
    assert "source_system=channel" in block
    assert "external_order_key=event.stripe_session_id" in block
    assert "rows=proof_row" in block
    assert 'requester="stripe_webhook"' in block


@pytest.mark.anyio
async def test_enqueue_receives_correct_kwargs(monkeypatch):
    """Dynamic assertion: fake DiagnosticQueue captures kwargs from the
    real call site. DB-free (dummy get_db override; no row inserted).
    """
    from httpx import ASGITransport, AsyncClient

    real_secret = "whsec_real_test_123"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", real_secret)

    # Reset both tracker identities (test pattern from test_replay_...).
    from revenue_os.api.sea.payments import get_quota_tracker as _canon_get_tracker

    _canon_get_tracker().reset()
    try:
        from graxia.packages.revenue_os.api.sea.payments import (
            get_quota_tracker as _shim_get_tracker,
        )

        _shim_get_tracker().reset()
    except Exception:
        _shim_get_tracker = None
    tenant_id = "t-kwargs-assert"
    session_id = "cs_kwargs_assert_001"
    try:
        _canon_get_tracker().reset(tenant_id=tenant_id)
    except Exception:
        pass
    if _shim_get_tracker is not None:
        try:
            _shim_get_tracker().reset(tenant_id=tenant_id)
        except Exception:
            pass

    from api.main import create_app as _create_app

    app = _create_app()

    async def _dummy_get_db():
        yield None

    for _mod_path in (
        "revenue_os.db",
        "graxia.packages.revenue_os.db",
    ):
        try:
            _mod = __import__(_mod_path, fromlist=["get_db"])
            app.dependency_overrides[_mod.get_db] = _dummy_get_db
        except Exception:
            continue
    try:
        import revenue_os.api.sea.payments as _pay_canon
        app.dependency_overrides[_pay_canon.get_db] = _dummy_get_db
    except Exception:
        pass
    try:
        import graxia.packages.revenue_os.api.sea.payments as _pay_shim
        app.dependency_overrides[_pay_shim.get_db] = _dummy_get_db
    except Exception:
        pass

    captured = {"kwargs": None, "n": 0}
    from revenue_os.services.sea.diagnostic_queue import EnqueueResult

    async def _fake_enqueue(self, db, *args, **kwargs):
        captured["n"] += 1
        captured["kwargs"] = dict(kwargs)
        return EnqueueResult(
            accepted=True,
            batch_id="batch_kwargs_assert",
            idempotency_key="test-key",
            reason="enqueued",
            duplicate=False,
        )

    def _fake_init(self, db=None, *args, **kwargs):
        self._pending = []
        self._is_killed = False
        self._recent_margins_pct = []

    for _dq_path in (
        "revenue_os.services.sea.diagnostic_queue",
        "graxia.packages.revenue_os.services.sea.diagnostic_queue",
    ):
        try:
            _m = __import__(_dq_path, fromlist=["DiagnosticQueue"])
            monkeypatch.setattr(_m.DiagnosticQueue, "__init__", _fake_init)
            monkeypatch.setattr(_m.DiagnosticQueue, "enqueue", _fake_enqueue)
        except Exception:
            continue

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        raw = json.dumps(
            _checkout_event(
                tenant_id=tenant_id, channel="tiktok", session_id=session_id
            ),
            separators=(",", ":"),
        ).encode()
        ts = str(int(time.time()))
        sig = hmac.new(
            real_secret.encode(), f"{ts}.{raw.decode()}".encode(), hashlib.sha256
        ).hexdigest()
        resp = await client.post(
            "/api/sea/payments/stripe-webhook",
            content=raw,
            headers={
                "Stripe-Signature": f"t={ts},v1={sig}",
                "Content-Type": "application/json",
            },
        )
        assert resp.status_code == 200, f"unexpected {resp.status_code}: {resp.text}"
        body = resp.json()
        assert body["accepted"] is True
        assert body["batch_id"] == "batch_kwargs_assert", (
            f"enqueue did not run successfully; reason={body.get('reason')!r}; "
            "this is the pre-existing enqueue-signature-mismatch bug"
        )

    assert captured["n"] == 1
    kw = captured["kwargs"]
    assert kw is not None
    assert kw["tenant_id"] == tenant_id
    assert kw["source_system"] == "tiktok", (
        f"expected channel value to flow into source_system; got {kw.get('source_system')!r}"
    )
    assert kw["external_order_key"] == session_id
    assert isinstance(kw["rows"], list) and len(kw["rows"]) == 1
    assert kw["rows"][0]["channel"] == "tiktok"
    assert kw["rows"][0]["amount_minor"] == 490000
    assert kw["rows"][0]["currency"] == "THB"
    assert kw["requester"] == "stripe_webhook"
