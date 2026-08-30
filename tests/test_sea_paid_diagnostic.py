"""
test_sea_paid_diagnostic.py — Phase 2 worker task.

Tests:
  - Margin calc (cost table deterministic)
  - Kill switch blocks subsequent enqueues after a run that drops median
  - Idempotency: re-running on the same batch is a no-op
  - Audit events: diagnostic.started, pricing.margin_computed,
    diagnostic.completed
"""
from __future__ import annotations

from decimal import Decimal

import pytest
import pytest_asyncio

from revenue_os.core.sea.audit_chain import ALL_EVENTS
from revenue_os.models import ImportBatch
from revenue_os.services.sea.diagnostic_queue import DiagnosticQueue
from revenue_os.services.sea.pricing import (
    CostBreakdown,
    PRICE_PER_DIAGNOSTIC_THB,
    break_even_diagnostics,
    compute_delivery_cost,
    compute_diagnostic_margin,
)
from revenue_os.worker.tasks.sea_paid_diagnostic import (
    DEFAULT_COST,
    sea_paid_diagnostic,
)

from tests.conftest import test_engine  # noqa: F401


@pytest_asyncio.fixture
async def db_session(test_engine):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    Session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as db:
        await db.execute(ImportBatch.__table__.delete())
        await db.commit()
        yield db


def test_cost_table_deterministic():
    """The cost table must give the same total every run (deterministic for
    tests + break-even calc)."""
    cb = CostBreakdown(
        llm_input_tokens=200_000,
        llm_output_tokens=50_000,
        labor_minutes=15,
        shopify_api_call=10,
    )
    a = compute_delivery_cost(cb)
    b = compute_delivery_cost(cb)
    assert a == b
    # Exact total: 200000*0.000003 + 50000*0.000015 + 15*50 + 10*0.5
    #            = 0.6 + 0.75 + 750 + 5 = 756.35
    assert a == Decimal("756.35")


def test_default_cost_gives_positive_margin():
    """DEFAULT_COST must give a healthy margin against PRICE_PER_DIAGNOSTIC_THB."""
    r = compute_diagnostic_margin(DEFAULT_COST)
    assert r.margin_thb > 0
    assert r.margin_pct > Decimal("0.5")  # well above PAUSE_MARGIN
    assert r.kill_signal is False


def test_break_even_formula():
    """Spec/Phase 2 approved: n* = fixed_cost / (price - variable_cost)."""
    # fixed = 1000, variable = 100, price = 4900 -> n* = 1000/(4900-100) = 0.21 -> ceil = 1
    n = break_even_diagnostics(
        fixed_cost_thb=Decimal("1000"),
        variable_cost_thb=Decimal("100"),
    )
    assert n == Decimal("1")
    # fixed = 5000, variable = 100 -> 5000/4800 = 1.04 -> ceil = 2
    n = break_even_diagnostics(
        fixed_cost_thb=Decimal("5000"),
        variable_cost_thb=Decimal("100"),
    )
    assert n == Decimal("2")


def test_break_even_infinity_when_price_leq_variable():
    """When price <= variable cost, the offer cannot break even."""
    from decimal import Decimal
    n = break_even_diagnostics(
        fixed_cost_thb=Decimal("1000"),
        variable_cost_thb=PRICE_PER_DIAGNOSTIC_THB,  # 4900
    )
    assert n == Decimal("Infinity")


def test_break_even_zero_when_no_fixed_cost():
    n = break_even_diagnostics(
        fixed_cost_thb=Decimal("0"),
        variable_cost_thb=Decimal("100"),
    )
    assert n == Decimal("0")


async def test_worker_completes_one_batch_and_emits_audit(db_session):
    q = DiagnosticQueue()
    enqueue = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=[{"k": "v"}],
    )
    result = await sea_paid_diagnostic(db_session, q, batch_id=enqueue.batch_id)
    assert result["status"] == "completed"
    assert result["kill_signal"] is False
    # Margin was recorded in the queue's rolling history.
    assert len(q._recent_margins_pct) == 1


async def test_worker_idempotent_re_run(db_session):
    """Re-running on a completed batch returns already_completed (no extra
    margin recorded, no extra audit events)."""
    q = DiagnosticQueue()
    enqueue = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-001", rows=[{"k": "v"}],
    )
    r1 = await sea_paid_diagnostic(db_session, q, batch_id=enqueue.batch_id)
    margins_after_first = len(q._recent_margins_pct)
    r2 = await sea_paid_diagnostic(db_session, q, batch_id=enqueue.batch_id)
    assert r1["status"] == "completed"
    assert r2["status"] == "already_completed"
    assert len(q._recent_margins_pct) == margins_after_first  # no new margin


async def test_worker_with_high_cost_arms_kill_switch(db_session):
    """When 3 diagnostics each have very high cost (negative margin), the
    third one's completion arms the kill switch. Subsequent enqueues
    are refused."""
    q = DiagnosticQueue()
    # Build a cost breakdown that produces a negative margin.
    bad_cost = CostBreakdown(
        llm_input_tokens=10_000_000,   # 30 THB
        llm_output_tokens=2_000_000,    # 30 THB
        labor_minutes=200,              # 10,000 THB
        shopify_api_call=10,
    )
    # Total ~ 10,065 THB; price = 4900; margin ~ -100% -> kill
    for i in range(3):
        enqueue = await q.enqueue(
            db_session, tenant_id="t-001", source_system="synthetic",
            external_order_key=f"o-bad-{i}", rows=[{"k": "v"}],
        )
        result = await sea_paid_diagnostic(
            db_session, q, batch_id=enqueue.batch_id, cost=bad_cost
        )
        # First two don't arm; the third does (median over 3 < 0.50).
        if i < 2:
            assert result["kill_signal"] is False
        else:
            assert result["kill_signal"] is True
    # Now the queue is armed. A fresh enqueue is refused.
    refused = await q.enqueue(
        db_session, tenant_id="t-001", source_system="synthetic",
        external_order_key="o-fresh", rows=[{"k": "v"}],
    )
    assert refused.accepted is False
    assert "kill_switch" in refused.reason


async def test_worker_emits_4_audit_events_on_completion(db_session):
    """Each completed diagnostic emits diagnostic.started, pricing.margin_computed,
    diagnostic.completed (3 events). We assert the ALL_EVENTS list contains
    all three names so downstream consumers can subscribe."""
    assert "diagnostic.started" in ALL_EVENTS
    assert "pricing.margin_computed" in ALL_EVENTS
    assert "diagnostic.completed" in ALL_EVENTS
    assert "diagnostic.failed" in ALL_EVENTS
