"""
test_sea_freshness.py — spec L160-164 per-source thresholds.

orders: 24h, products: 7d, shipping_rates: 7d, market_assumptions: 30d.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from core.sea.freshness import (
    THRESHOLDS_HOURS,
    check,
    is_stale,
)


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


def test_thresholds_match_spec():
    assert THRESHOLDS_HOURS["orders"] == 24
    assert THRESHOLDS_HOURS["products"] == 24 * 7
    assert THRESHOLDS_HOURS["shipping_rates"] == 24 * 7
    assert THRESHOLDS_HOURS["market_assumptions"] == 24 * 30


def test_fresh_orders():
    r = check("orders", NOW - timedelta(hours=23), NOW)
    assert not r.is_stale
    assert r.blocked_metrics == ()


def test_stale_orders_blocks_decision():
    r = check("orders", NOW - timedelta(hours=25), NOW, blocked_metrics=("contribution_per_order",))
    assert r.is_stale
    assert "contribution_per_order" in r.blocked_metrics


def test_fresh_products_within_week():
    r = check("products", NOW - timedelta(days=6, hours=23), NOW)
    assert not r.is_stale


def test_stale_products_past_seven_days():
    r = check("products", NOW - timedelta(days=8), NOW)
    assert r.is_stale


def test_market_assumptions_thirty_day_window():
    fresh = check("market_assumptions", NOW - timedelta(days=29), NOW)
    stale = check("market_assumptions", NOW - timedelta(days=31), NOW)
    assert not fresh.is_stale
    assert stale.is_stale


def test_is_stale_helper():
    assert is_stale("orders", NOW - timedelta(hours=25), NOW)
    assert not is_stale("orders", NOW - timedelta(hours=23), NOW)
