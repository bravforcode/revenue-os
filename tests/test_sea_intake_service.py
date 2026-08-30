"""
test_sea_intake_service.py — DB-bound intake + decision glue.

Tests the bridge between Phase 1 (intake → OrderSnapshot list) and
Phase 2 (decision → TenantDecision). Pure-Python, no DB.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from revenue_os.core.sea.intake import (
    default_reporting_config,
    parse_orders_csv,
)
from revenue_os.schemas_pkg.sea_proof_to_profit import Decision
from revenue_os.services.sea.intake_service import (
    fingerprint_intake,
    intake_and_decide,
    price_thb_for_diagnostic,
)
from revenue_os.services.sea.pricing import (
    PRICE_PER_DIAGNOSTIC_THB,
)


SAMPLE_ORDERS = """\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,discounts,cogs,payment_fee,destination_country,item_quantities,source_version
t-001,synthetic,o-1,2026-08-30T11:00:00Z,THB,500.00,0,200,15,SG,1,v1
"""


def test_price_thb_for_diagnostic():
    """Single source of truth for the diagnostic price."""
    assert price_thb_for_diagnostic() == PRICE_PER_DIAGNOSTIC_THB
    assert price_thb_for_diagnostic() == Decimal("4900")


def test_intake_and_decide_with_fresh_orders_returns_go():
    intake = parse_orders_csv(SAMPLE_ORDERS)
    d = intake_and_decide(intake)
    assert d.decision == Decision.GO
    assert d.metric_set is not None


def test_intake_and_decide_with_no_orders_returns_blocked():
    from revenue_os.core.sea.intake import IntakeResult
    empty = IntakeResult(orders=(), products=(), row_counts={}, completeness={})
    d = intake_and_decide(empty)
    assert d.decision == Decision.BLOCKED
    assert "no_orders" in d.blocked_reasons


def test_intake_and_decide_with_stale_orders_returns_gather_data():
    csv_text = """\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,discounts,cogs,payment_fee,destination_country,item_quantities,source_version
t-001,synthetic,o-stale,2026-08-25T11:00:00Z,THB,500.00,0,200,15,SG,1,v1
"""
    intake = parse_orders_csv(csv_text)
    d = intake_and_decide(intake)
    assert d.decision == Decision.GATHER_DATA


def test_fingerprint_intake_is_deterministic():
    a = parse_orders_csv(SAMPLE_ORDERS)
    b = parse_orders_csv(SAMPLE_ORDERS)
    fa = fingerprint_intake(a)
    fb = fingerprint_intake(b)
    assert fa == fb
    assert len(fa) == 64  # SHA-256 hex


def test_fingerprint_intake_changes_with_content():
    csv1 = SAMPLE_ORDERS
    csv2 = SAMPLE_ORDERS.replace("o-1", "o-2")
    f1 = fingerprint_intake(parse_orders_csv(csv1))
    f2 = fingerprint_intake(parse_orders_csv(csv2))
    assert f1 != f2


def test_fingerprint_intake_changes_with_order_count():
    """Same content, different row count = different fingerprint."""
    csv_single = SAMPLE_ORDERS
    csv_double = csv_single + "\n" + SAMPLE_ORDERS.replace("o-1", "o-2")
    f1 = fingerprint_intake(parse_orders_csv(csv_single))
    f2 = fingerprint_intake(parse_orders_csv(csv_double))
    assert f1 != f2
