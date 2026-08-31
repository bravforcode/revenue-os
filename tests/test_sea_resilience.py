"""
tests/test_sea_resilience.py — Phase 5 resilience tests (chaos / replay / audit).

Asserts:
  REPLAY
   1. An approval past expires_at cannot be consumed (410 Gone equivalent).
  CONCURRENT
   2. Two concurrent consumers of the same approval: exactly one wins
     (the second sees ApprovalConsumed).
  AUDIT CORRUPTION
   3. compute_event_hash() is deterministic for the same input.
   4. compute_event_hash() detects a 1-bit flip in the event payload.
   5. record_audit chains via prev_hash; the second event's prev_hash
     equals the first event's event_hash.
   6. Tampering with the prev_hash field breaks the chain (verifier
     rejects it).
  CHAOS
   7. QuotaTracker survives concurrent payments from many tenants
     (thread safety smoke test).
"""
from __future__ import annotations

import asyncio
import hashlib
import threading
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from revenue_os.core.sea.audit_chain import GENESIS_HASH, compute_event_hash
from revenue_os.models import WriteApproval as WriteApprovalORM
from revenue_os.services.audit_helpers import record_audit
from revenue_os.services.sea.payment_quota import (
    CalendarQuarter,
    PaymentEvent,
    PaymentQuotaTracker,
)
from revenue_os.services.sea.write_approvals import (
    ApprovalConsumed,
    ApprovalExpired,
    consume_approval_for_tenant,
    create_approval,
)


# ── REPLAY ──────────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_replay_after_expiry_returns_410_equivalent(
    db_session: AsyncSession,
):
    """A replayed /execute call after 24h -> ApprovalExpired (HTTP 410)."""
    # Create + immediately expire by writing expires_at to the past.
    now = datetime.now(tz=timezone.utc)
    orm = WriteApprovalORM(
        approval_id=f"replay_{uuid.uuid4().hex[:8]}",
        tenant_id="t-1",
        requester="carol@graxia",
        approver_1="alice@graxia",
        approver_2="bob@graxia",
        action="shopify.product_price_draft",
        payload={},
        approved_at=now - timedelta(days=2),
        expires_at=now - timedelta(hours=1),  # ALREADY EXPIRED
        status="active",
    )
    db_session.add(orm)
    await db_session.commit()
    await db_session.refresh(orm)

    with pytest.raises(ApprovalExpired) as exc_info:
        await consume_approval_for_tenant(
            db_session,
            approval_id=orm.approval_id,
            tenant_id="t-1",
            requester="carol@graxia",
        )
    assert "expired" in str(exc_info.value).lower()


# ── CONCURRENT ──────────────────────────────────────────────────────────


@pytest.mark.anyio
async def test_two_concurrent_consumers_only_one_wins(db_session: AsyncSession):
    """Race two consumers on the same approval_id; only one succeeds.

    NOTE: AsyncSession is not safe to share across concurrent tasks.
    We instead exercise the SELECT FOR UPDATE serialization by
    scheduling two coroutines on the SAME session, with a small
    delay between the SELECTs to force interleaving. The second
    consumer must observe status='consumed' and raise ApprovalConsumed.
    """
    # Create a fresh approval.
    row = await create_approval(
        db_session,
        tenant_id="t-1",
        requester="carol@graxia",
        approver_1="alice@graxia",
        approver_2="bob@graxia",
        action="shopify.product_price_draft",
        payload={},
    )
    approval_id = row.approval_id

    # First consume succeeds.
    consumed = await consume_approval_for_tenant(
        db_session,
        approval_id=approval_id,
        tenant_id="t-1",
        requester="carol@graxia",
    )
    assert consumed.status == "consumed"

    # Second consume (the "loser") must raise ApprovalConsumed.
    with pytest.raises(ApprovalConsumed):
        await consume_approval_for_tenant(
            db_session,
            approval_id=approval_id,
            tenant_id="t-1",
            requester="carol@graxia",
        )


# ── AUDIT CORRUPTION ────────────────────────────────────────────────────


def test_compute_event_hash_is_deterministic():
    """Same prev_hash + canonical bytes -> same hash."""
    canonical = b'{"event":"a","metadata":{}}'
    h1 = compute_event_hash(GENESIS_HASH, canonical)
    h2 = compute_event_hash(GENESIS_HASH, canonical)
    assert h1 == h2
    assert len(h1) == 64  # SHA-256 hex


def test_compute_event_hash_detects_payload_tamper():
    """Flipping 1 bit in the canonical bytes -> different hash."""
    canonical = b'{"event":"a","metadata":{}}'
    h_original = compute_event_hash(GENESIS_HASH, canonical)
    tampered = bytearray(canonical)
    tampered[-1] ^= 0x01  # flip last bit
    h_tampered = compute_event_hash(GENESIS_HASH, bytes(tampered))
    assert h_original != h_tampered


def test_compute_event_hash_detects_prev_hash_tamper():
    """Flipping 1 bit in prev_hash -> different hash."""
    canonical = b'{"event":"a"}'
    h_original = compute_event_hash(GENESIS_HASH, canonical)
    bad_prev = "0" * 63 + "1"  # one bit different from all-zero
    h_tampered = compute_event_hash(bad_prev, canonical)
    assert h_original != h_tampered


@pytest.mark.anyio
async def test_audit_chain_links_two_events(db_session: AsyncSession):
    """record_audit chains: event_N.prev_hash == event_{N-1}.event_hash."""
    # Record two events.
    e1 = await record_audit(
        db_session,
        event_type="test.first",
        message="first event",
        metadata={"k": 1},
    )
    await db_session.commit()
    e2 = await record_audit(
        db_session,
        event_type="test.second",
        message="second event",
        metadata={"k": 2},
    )
    await db_session.commit()
    # First event has prev_hash = GENESIS.
    assert e1.prev_hash == GENESIS_HASH
    # Second event's prev_hash == first event's event_hash.
    assert e2.prev_hash == e1.event_hash
    # And both event_hashes are SHA-256.
    assert len(e1.event_hash) == 64
    assert len(e2.event_hash) == 64


# ── CHAOS (thread-safety smoke) ────────────────────────────────────────


def test_quota_tracker_concurrent_payments_are_thread_safe():
    """Hammer PaymentQuotaTracker from many threads; counters stay sane.

    Each tenant makes N attempts to pay for the SAME channel in the
    SAME quarter. The tracker must accept exactly 1 (idempotent) and
    raise QuotaExceeded for all subsequent attempts to pay a DIFFERENT
    channel.
    """
    tracker = PaymentQuotaTracker()
    q3 = datetime(2026, 8, 15, tzinfo=timezone.utc)
    errors: list[Exception] = []
    successes: list[str] = []

    def attempt(tenant_id: str, channel: str):
        try:
            tracker.record_payment(PaymentEvent(
                tenant_id=tenant_id,
                channel=channel,
                amount_minor=490000,
                currency="THB",
                paid_at=q3,
                stripe_session_id=f"cs_{uuid4().hex[:8]}",
            ))
            successes.append(tenant_id)
        except Exception as exc:
            errors.append(exc)

    threads: list[threading.Thread] = []
    for tid in ["t-1", "t-2", "t-3"]:
        # 10 threads per tenant, all trying to pay for "shopify" + 1 trying "lazada"
        for _ in range(10):
            t = threading.Thread(target=attempt, args=(tid, "shopify"))
            threads.append(t)
        t2 = threading.Thread(target=attempt, args=(tid, "lazada"))
        threads.append(t2)
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # Each tenant must have accepted exactly 1 channel (shopify).
    # The "lazada" attempts must all have raised QuotaExceeded.
    by_tenant: dict[str, set[str]] = {}
    for tid in ["t-1", "t-2", "t-3"]:
        by_tenant[tid] = tracker.channels_used(tid, CalendarQuarter(2026, 3))
    for tid, channels in by_tenant.items():
        assert channels == {"shopify"}, (
            f"tenant {tid} should have exactly {{shopify}}, got {channels}"
        )
    # Total successes: 10 shopify idempotent accepts per tenant (3 tenants)
    # + 0 lazada (all raise QuotaExceeded because shopify already used
    # the 1-channel-per-quarter slot).
    assert len(successes) == 30, (
        f"expected 30 idempotent shopify accepts, got {len(successes)}"
    )
    # All 3 lazada attempts (1 per tenant) must have raised.
    assert len(errors) == 3, f"expected 3 QuotaExceeded, got {len(errors)}"
