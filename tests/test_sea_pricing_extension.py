"""
test_sea_pricing_extension.py — Phase 2 additions to services/sea/pricing.py.

Tests:
  - PRICE_PER_DIAGNOSTIC_THB = 4900
  - COST_TABLE values are correct (deterministic)
  - compute_delivery_cost + compute_diagnostic_margin
  - break_even_diagnostics (formula + edge cases)
  - kill_switch_active (3+ samples, median < threshold)
  - PricingResult.to_audit_metadata shape
"""
from __future__ import annotations

from decimal import Decimal

import pytest

from revenue_os.services.sea.pricing import (
    COST_TABLE,
    CONTINUE_MARGIN,
    PAUSE_MARGIN,
    PRICE_PER_DIAGNOSTIC_THB,
    CostBreakdown,
    PricingResult,
    break_even_diagnostics,
    compute_delivery_cost,
    compute_diagnostic_margin,
    kill_switch_active,
    review_pricing,
)


# ── Phase 0 logic (regression) ─────────────────────────────────────────────
def test_phase0_review_pricing_still_works():
    """Phase 0's `review_pricing()` must remain unchanged. This is the
    regression guard against accidental deletion."""
    delivered = [(Decimal("1000"), Decimal("3000"))] * 3
    d = review_pricing(delivered)
    assert d.action == "continue"


# ── Phase 2 additions ─────────────────────────────────────────────────────
def test_price_per_diagnostic_thb():
    assert PRICE_PER_DIAGNOSTIC_THB == Decimal("4900")


def test_cost_table_has_all_4_keys():
    assert set(COST_TABLE.keys()) == {
        "llm_input_tokens", "llm_output_tokens",
        "labor_minutes", "shopify_api_call",
    }


def test_cost_table_spot_check():
    # Sonnet-tier rates + ฿3,000/hr labor + ฿0.50/call.
    assert COST_TABLE["llm_input_tokens"] == Decimal("0.000003")
    assert COST_TABLE["llm_output_tokens"] == Decimal("0.000015")
    assert COST_TABLE["labor_minutes"] == Decimal("50")
    assert COST_TABLE["shopify_api_call"] == Decimal("0.50")


def test_cost_breakdown_total():
    cb = CostBreakdown(llm_input_tokens=1000, llm_output_tokens=1000, labor_minutes=1, shopify_api_call=1)
    expected = (
        Decimal("1000") * COST_TABLE["llm_input_tokens"]
        + Decimal("1000") * COST_TABLE["llm_output_tokens"]
        + Decimal("1") * COST_TABLE["labor_minutes"]
        + Decimal("1") * COST_TABLE["shopify_api_call"]
    )
    assert cb.total() == expected


def test_compute_delivery_cost_deterministic():
    cb = CostBreakdown(llm_input_tokens=10_000)
    assert compute_delivery_cost(cb) == compute_delivery_cost(cb)


def test_compute_diagnostic_margin_positive():
    cb = CostBreakdown(llm_input_tokens=100, llm_output_tokens=100, labor_minutes=1, shopify_api_call=1)
    r = compute_diagnostic_margin(cb)
    assert r.price_thb == PRICE_PER_DIAGNOSTIC_THB
    assert r.delivery_cost_thb > 0
    assert r.margin_thb == r.price_thb - r.delivery_cost_thb
    assert r.margin_pct > 0
    assert r.kill_signal is False


def test_compute_diagnostic_margin_kill_when_cost_exceeds_price():
    """Cost > price => negative margin => kill_signal=True."""
    cb = CostBreakdown(
        llm_input_tokens=10_000_000,  # 30 THB
        llm_output_tokens=2_000_000,   # 30 THB
        labor_minutes=200,             # 10,000 THB
    )
    r = compute_diagnostic_margin(cb)
    assert r.margin_thb < 0
    assert r.kill_signal is True


def test_kill_switch_active_under_3_samples():
    """Spec: kill switch needs >= 3 samples before activating."""
    assert kill_switch_active([Decimal("0.10")]) is False
    assert kill_switch_active([Decimal("0.10"), Decimal("0.10")]) is False


def test_kill_switch_active_with_3_below_threshold():
    assert kill_switch_active(
        [Decimal("0.20"), Decimal("0.30"), Decimal("0.10")]
    ) is True


def test_kill_switch_inactive_with_3_above_threshold():
    assert kill_switch_active(
        [Decimal("0.60"), Decimal("0.70"), Decimal("0.80")]
    ) is False


def test_kill_switch_active_uses_median():
    """Even with 3 samples, the median must be below threshold."""
    # 2 below + 1 above; median = below
    assert kill_switch_active(
        [Decimal("0.20"), Decimal("0.30"), Decimal("0.90")]
    ) is True
    # 2 above + 1 below; median = above
    assert kill_switch_active(
        [Decimal("0.20"), Decimal("0.70"), Decimal("0.90")]
    ) is False


def test_pricing_result_to_audit_metadata_shape():
    r = compute_diagnostic_margin(CostBreakdown(labor_minutes=5))
    md = r.to_audit_metadata()
    for k in ("price_thb", "delivery_cost_thb", "margin_thb", "margin_pct", "kill_signal", "reason"):
        assert k in md


def test_break_even_zero_fixed_cost():
    assert break_even_diagnostics(Decimal("0"), Decimal("100")) == Decimal("0")


def test_break_even_one_diagnostic():
    """fixed=100, var=100, price=4900 -> ceil(100/4800) = 1."""
    assert break_even_diagnostics(Decimal("100"), Decimal("100")) == Decimal("1")


def test_break_even_unprofitable_returns_infinity():
    """When price <= variable cost, n* = Infinity (no path to break even)."""
    assert break_even_diagnostics(Decimal("1000"), PRICE_PER_DIAGNOSTIC_THB) == Decimal("Infinity")
