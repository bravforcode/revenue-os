"""
test_sea_pricing.py — spec L327-331 break-even + kill rules.

After 3 paid diagnostics:
  - continue if margin >= 60%
  - stop if margin < 50% OR median cost > 50% of price
  - otherwise: raise price or reduce scope
"""
from __future__ import annotations

import inspect
from decimal import Decimal

import pytest

from revenue_os.services.sea.pricing import (
    CONTINUE_MARGIN,
    COST_OVER_PRICE,
    PAUSE_MARGIN,
    PRICE_PER_DIAGNOSTIC_THB,
    TIERS,
    ANNUAL_DISCOUNT_PCT,
    annual_price,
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


# ── Phase 7+ tier packaging ────────────────────────────────────────────


def test_tiers_present_and_strictly_ordered():
    """Diagnostic < Pilot < Retainer; diagnostic matches the flat price."""
    assert TIERS["diagnostic"] == PRICE_PER_DIAGNOSTIC_THB
    assert TIERS["diagnostic"] < TIERS["pilot"] < TIERS["retainer"]


def test_pilot_covers_5_diagnostic_worth_of_half_cost():
    """Pilot must cover ≥ 5 diagnostics' half-cost delivery (sanity)."""
    from revenue_os.services.sea.pricing import CostBreakdown
    breakdown = CostBreakdown(
        llm_input_tokens=200_000, llm_output_tokens=50_000, labor_minutes=60,
        shopify_api_call=20,
    )
    five_diag_var = breakdown.total() * 5
    # Pilot must be at least 2.5x one diagnostic (covers 5x half-cost).
    assert TIERS["pilot"] >= five_diag_var


def test_annual_price_applies_17pct_discount_quantized_to_baht():
    """Annual = 12 * monthly * (1 - 17%), rounded to whole baht."""
    monthly = TIERS["pilot"]
    expected = (monthly * 12 * (1 - ANNUAL_DISCOUNT_PCT)).quantize(Decimal("1"))
    assert annual_price(monthly) == expected
    # Sanity: discount > 0 and < 50% (2 months free, not 6).
    assert Decimal("0") < ANNUAL_DISCOUNT_PCT < Decimal("0.5")


def test_review_pricing_signature_unchanged_after_tier_addition():
    """Phase 7+ must not break the existing Phase 2 review_pricing contract."""
    import inspect

    sig = inspect.signature(review_pricing)
    assert list(sig.parameters) == ["delivered"]
    # Existing action: continue
    d = review_pricing([(Decimal("1000"), Decimal("3000"))] * 3)
    assert d.action == "continue"
