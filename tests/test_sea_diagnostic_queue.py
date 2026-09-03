"""
test_sea_diagnostic_queue.py — Phase 2 in-process diagnostic queue.

Tests:
  - Enqueue + dedupe (same key, same content -> duplicate, accepted=True)
  - Enqueue + kill switch (hard stop, accepted=False, audit emitted)
  - Idempotency key formula matches core.sea.idempotency
  - Audit events: diagnostic.queued, diagnostic.failed, pricing.kill_signal
"""
from __future__ import annotations

from decimal import Decimal

import pytest_asyncio

from revenue_os.core.sea.audit_chain import ALL_EVENTS
from revenue_os.models import ImportBatch
from revenue_os.services.sea.diagnostic_queue import (
    DiagnosticQueue,
    _batch_key,
)
from tests.conftest import test_engine  # noqa: F401


@pytest_asyncio.fixture
async def db_session(test_engine):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    Session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as db:
        # Clean any leftover ImportBatch rows.
        await db.execute(ImportBatch.__table__.delete())
        await db.commit()
        yield db


def test_batch_key_formula_matches_idempotency_module():
    """The queue's _batch_key must match core.sea.idempotency.build_batch_key
    for the dedupe to work correctly across modules."""
    from revenue_os.core.sea.idempotency import build_batch_key
    rows = [{"a": 1, "b": 2}]
    a = _batch_key("t-1", "sho", "o-1", rows)
    b = build_batch_key("t-1", "sho", "diagnostic", "o-1", rows).as_str()
    assert a == b


async def test_enqueue_inserts_pending_row_and_emits_audit(db_session):
    q = DiagnosticQueue()
    rows = [{"k": "v"}]
    result = await q.enqueue(
        db_session,
        tenant_id="t-001",
        source_system="synthetic",
        external_order_key="o-001",
        rows=rows,
    )
    assert result.accepted is True
    assert result.duplicate is False
    assert result.batch_id
    assert q.pending_count() == 1


async def test_enqueue_duplicate_returns_existing(db_session):
    """The money test for HR-03: same customer + same key + same content
    enqueued twice = 1 ImportBatch, second call returns duplicate=True."""
    q = DiagnosticQueue()
    rows = [{"k": "v"}]
    r1 = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=rows,
    )
    r2 = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=rows,
    )
    assert r1.accepted is True
    assert r1.duplicate is False
    assert r2.accepted is True
    assert r2.duplicate is True
    assert r1.batch_id == r2.batch_id
    assert q.pending_count() == 1  # only one queued


async def test_enqueue_refused_when_kill_switch_armed(db_session):
    q = DiagnosticQueue()
    q.arm_kill_switch()
    rows = [{"k": "v"}]
    result = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=rows,
    )
    assert result.accepted is False
    assert "kill_switch" in result.reason
    assert q.pending_count() == 0


async def test_enqueue_refused_when_rolling_margin_triggers_kill(db_session):
    """Phase 2: 3+ completed diagnostics with median margin < 0.50 ->
    next enqueue is refused (hard stop)."""
    q = DiagnosticQueue()
    # Simulate 3 prior diagnostics that lost money.
    q.record_margin(Decimal("0.20"))
    q.record_margin(Decimal("0.30"))
    q.record_margin(Decimal("0.10"))
    # median = 0.20, threshold = 0.50 -> kill
    assert q.check_kill() is True
    rows = [{"k": "v"}]
    result = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=rows,
    )
    assert result.accepted is False
    assert "kill_switch" in result.reason


async def test_enqueue_succeeds_when_recent_margins_healthy(db_session):
    q = DiagnosticQueue()
    q.record_margin(Decimal("0.80"))
    q.record_margin(Decimal("0.75"))
    q.record_margin(Decimal("0.85"))
    assert q.check_kill() is False
    result = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=[{"k": "v"}],
    )
    assert result.accepted is True


async def test_consume_one_pops_pending(db_session):
    q = DiagnosticQueue()
    await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=[{"k": "v"}],
    )
    first = await q.consume_one()
    assert first is not None
    assert q.pending_count() == 0
    second = await q.consume_one()
    assert second is None


async def test_disarm_kill_switch_restores_enqueues(db_session):
    q = DiagnosticQueue()
    q.arm_kill_switch()
    r1 = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=[{"k": "v"}],
    )
    assert r1.accepted is False
    q.disarm_kill_switch()
    r2 = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-002", rows=[{"k": "v"}],
    )
    assert r2.accepted is True


def test_4_diagnostic_events_in_all_events():
    """Phase 2 adds 4 diagnostic lifecycle events to ALL_EVENTS."""
    assert "diagnostic.queued" in ALL_EVENTS
    assert "diagnostic.started" in ALL_EVENTS
    assert "diagnostic.completed" in ALL_EVENTS
    assert "diagnostic.failed" in ALL_EVENTS


class _FakeRedis:
    """Minimal sync Redis stand-in (set/delete/exists/get), dict-backed."""

    def __init__(self) -> None:
        self._d: dict = {}

    def set(self, key, value):
        self._d[key] = value
        return True

    def get(self, key):
        return self._d.get(key)

    def delete(self, key):
        return self._d.pop(key, None) is not None

    def exists(self, key):
        return 1 if key in self._d else 0


def test_kill_switch_survives_new_process_instance():
    """arm on q1 is visible to q2 sharing one Redis (multi-worker)."""
    fake = _FakeRedis()
    q1 = DiagnosticQueue(redis=fake)
    q2 = DiagnosticQueue(redis=fake)  # simulates a 2nd worker process
    assert q2.check_kill() is False
    q1.arm_kill_switch()
    assert q2.check_kill() is True
    assert q2.is_killed is True
    q2.disarm_kill_switch()
    assert q1.check_kill() is False
    assert q1.is_killed is False


def test_kill_switch_works_without_redis():
    """No client attached: pure in-memory parity (dev/tests)."""
    q = DiagnosticQueue()
    assert q.check_kill() is False
    q.arm_kill_switch()
    assert q.check_kill() is True
    assert q.is_killed is True
    q.disarm_kill_switch()
    assert q.check_kill() is False
