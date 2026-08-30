"""
test_sea_decision.py — decision engine for the internal proof report.

Spec L115-118 + L186-190: decision engine outputs GO / PAUSE / GATHER_DATA /
BLOCKED based on freshness, FX, pricing kill switch.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from revenue_os.core.sea.intake import (
    default_reporting_config,
    parse_orders_csv,
)
from revenue_os.schemas_pkg.sea_proof_to_profit import Decision
from revenue_os.services.sea.decision_engine import decide, TenantDecision


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)
FRESH_OCCURRED = NOW - timedelta(hours=1)  # 1h ago = fresh
STALE_OCCURRED = NOW - timedelta(days=3)    # 3d ago = stale for orders (24h)


def _orders_csv(occurred_at: str) -> str:
    return f"""\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,discounts,refunds,shipping_charged,tax,cogs,payment_fee,destination_country,item_quantities,source_version
t-001,synthetic,o-1,{occurred_at},THB,500.00,0,0,0,0,250,15,SG,1,v1
"""


def test_decide_with_no_orders_returns_blocked():
    cfg = default_reporting_config()
    d = decide(orders=[], products=[], cfg=cfg, now=NOW)
    assert d.decision == Decision.BLOCKED
    assert "no_orders" in d.blocked_reasons


def test_decide_with_fresh_native_orders_returns_go():
    cfg = default_reporting_config()
    orders = parse_orders_csv(_orders_csv("2026-08-30T11:00:00Z")).orders
    d = decide(orders=orders, products=[], cfg=cfg, now=NOW)
    assert d.decision == Decision.GO
    assert d.metric_set is not None
    assert d.stale_sources == ()


def test_decide_with_stale_orders_returns_gather_data():
    cfg = default_reporting_config()
    orders = parse_orders_csv(_orders_csv("2026-08-27T12:00:00Z")).orders
    d = decide(orders=orders, products=[], cfg=cfg, now=NOW)
    assert d.decision == Decision.GATHER_DATA
    assert "stale_data" in d.blocked_reasons
    assert any("o-1" in s for s in d.stale_sources)


def test_decide_with_missing_fx_returns_blocked():
    cfg = default_reporting_config()
    csv_text = """\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,destination_country
t-001,synthetic,o-jpy,2026-08-30T11:00:00Z,JPY,500.00,JP
"""
    orders = parse_orders_csv(csv_text).orders
    d = decide(orders=orders, products=[], cfg=cfg, now=NOW)
    assert d.decision == Decision.BLOCKED
    assert any("missing_fx" in r for r in d.blocked_reasons)


def test_decide_with_kill_switch_active_returns_pause():
    """Build 3 orders with 8% margin (kill threshold per spec L331)."""
    cfg = default_reporting_config()
    csv_text = """\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,discounts,cogs,payment_fee,destination_country,item_quantities,source_version
t-001,synthetic,o-k1,2026-08-30T11:00:00Z,THB,1000.00,0,850,15,SG,1,v1
t-001,synthetic,o-k2,2026-08-30T11:00:00Z,THB,1000.00,0,850,15,SG,1,v1
t-001,synthetic,o-k3,2026-08-30T11:00:00Z,THB,1000.00,0,850,15,SG,1,v1
"""
    orders = parse_orders_csv(csv_text).orders
    d = decide(orders=orders, products=[], cfg=cfg, now=NOW)
    # Cost ~ 865, Price 1000, Margin ~ 13.5% -> kill
    assert d.decision == Decision.PAUSE
    assert d.pricing_action == "stop"


def test_decide_healthy_3_orders_returns_go():
    cfg = default_reporting_config()
    csv_text = """\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,discounts,cogs,payment_fee,destination_country,item_quantities,source_version
t-001,synthetic,o-h1,2026-08-30T11:00:00Z,THB,1000.00,0,200,15,SG,1,v1
t-001,synthetic,o-h2,2026-08-30T11:00:00Z,THB,1000.00,0,200,15,SG,1,v1
t-001,synthetic,o-h3,2026-08-30T11:00:00Z,THB,1000.00,0,200,15,SG,1,v1
"""
    orders = parse_orders_csv(csv_text).orders
    d = decide(orders=orders, products=[], cfg=cfg, now=NOW)
    # Cost ~ 215, Price 1000, Margin ~ 78% -> continue
    assert d.decision == Decision.GO
    assert d.pricing_action in ("continue", "")  # may not be set if margin is excellent
