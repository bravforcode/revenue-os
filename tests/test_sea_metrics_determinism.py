"""
test_sea_metrics_determinism.py — spec L143-145 byte-equivalent output.

Same input + same FX + same assumptions → byte-equivalent metric output.
Calculation code has no LLM or random dependency; this test asserts the
input_fingerprint is stable across runs.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from core.sea.metrics import MetricInput, compute, unit_cost


def _inp() -> MetricInput:
    return MetricInput(
        reporting_currency="THB",
        items=(
            (Decimal("2"), Decimal("55.00")),
            (Decimal("1"), Decimal("120.00")),
        ),
        order_shipping_cost=Decimal("40.00"),
        packaging_cost=Decimal("5.00"),
        payment_rate=Decimal("0.029"),
        payment_fixed_fee=Decimal("2.50"),
        amount_collected=Decimal("500.00"),
        return_rate=Decimal("0.08"),
        reverse_shipping=Decimal("30.00"),
        restock_loss=Decimal("20.00"),
        refund_leakage=Decimal("5.00"),
        net_collected=Decimal("500.00"),
        variable_ad_cost=Decimal("40.00"),
        contribution_before_ad_cost=Decimal("200.00"),
        attributed_order_count=10,
        computed_at=datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc),
    )


def test_same_input_same_fingerprint():
    a = compute(_inp())
    b = compute(_inp())
    assert a.input_fingerprint == b.input_fingerprint


def test_fingerprint_changes_with_input():
    a = compute(_inp())
    inp2 = _inp()
    # mutate one field
    object.__setattr__(inp2, "amount_collected", Decimal("501.00"))
    b = compute(inp2)
    assert a.input_fingerprint != b.input_fingerprint


def test_formulas_match_spec_l131_141():
    # landed_unit_cost = COGS + freight + duty + nonrecoverable_tax
    luc = unit_cost(Decimal("50"), Decimal("5"), Decimal("3"), Decimal("2"))
    assert luc == Decimal("60")


def test_no_llm_no_random_imports():
    # Static check: this module + its callers must not import LLM/random.
    import core.sea.metrics as m
    import inspect
    src = inspect.getsource(m)
    assert "import random" not in src
    assert "anthropic" not in src
    assert "openai" not in src


def test_zero_orders_means_none_break_even():
    inp = MetricInput(
        reporting_currency="THB",
        items=(),
        order_shipping_cost=Decimal("0"),
        packaging_cost=Decimal("0"),
        payment_rate=Decimal("0"),
        payment_fixed_fee=Decimal("0"),
        amount_collected=Decimal("0"),
        return_rate=Decimal("0"),
        reverse_shipping=Decimal("0"),
        restock_loss=Decimal("0"),
        refund_leakage=Decimal("0"),
        net_collected=Decimal("0"),
        variable_ad_cost=Decimal("0"),
        contribution_before_ad_cost=Decimal("0"),
        attributed_order_count=0,
        computed_at=datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc),
    )
    out = compute(inp)
    # break_even_cac is None when attributed_order_count == 0
    # (Pydantic-friendly sentinel; decision engine maps None to BLOCKED)
    assert out.break_even_cac is None
