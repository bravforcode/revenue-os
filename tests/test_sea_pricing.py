"""
test_sea_pricing.py — spec L327-331 break-even + kill rules.

After 3 paid diagnostics:
  - continue if margin >= 60%
  - stop if margin < 50% OR median cost > 50% of price
  - otherwise: raise price or reduce scope
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from revenue_os.services.sea.pricing import (
    CONTINUE_MARGIN,
    COST_OVER_PRICE,
    PAUSE_MARGIN,
    review_pricing,
)


def test_three_healthy_diagnostics_continue():
    # 1000 cost, 3000 price → margin 66.7%
    delivered = [(Decimal("1000"), Decimal("3000"))] * 3
    d = review_pricing(delivered)
    assert d.action == "continue"
    assert d.median_margin >= CONTINUE_MARGIN


def test_three_unhealthy_diagnostics_stop():
    # 1800 cost, 3000 price → margin 40%
    delivered = [(Decimal("1800"), Decimal("3000"))] * 3
    d = review_pricing(delivered)
    assert d.action == "stop"
    assert d.median_margin < PAUSE_MARGIN


def test_median_cost_over_50_pct_of_price_stops():
    # 1600 cost on 3000 price → 53% cost → 47% margin (under 50% so stop)
    delivered = [(Decimal("1600"), Decimal("3000"))] * 3
    d = review_pricing(delivered)
    assert d.action == "stop"
    assert d.median_cost > d.median_price * COST_OVER_PRICE


def test_borderline_triggers_raise_or_reduce():
    # 1400 cost, 3000 price → 53% margin (between 50% and 60%)
    delivered = [(Decimal("1400"), Decimal("3000"))] * 3
    d = review_pricing(delivered)
    assert d.action in ("raise", "reduce")


def test_empty_delivery_rejected():
    with pytest.raises(ValueError):
        review_pricing([])


def test_zero_price_rejected():
    with pytest.raises(ValueError):
        review_pricing([(Decimal("100"), Decimal("0"))])
