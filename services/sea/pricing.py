"""
Pricing service. Spec L327-331.

Phase 0: pure-Python `review_pricing()` (continue/stop/raise/reduce) is the
kill-switch reviewer used by services/sea/decision_engine.py for the
internal proof report. PRESERVED — do not delete.

Phase 2: ADDITIVE additions:
  - PRICE_PER_DIAGNOSTIC_THB: flat ฿4,900 per spec Section 3
  - COST_TABLE: deterministic per-unit costs (LLM tokens, labor, API calls)
  - compute_delivery_cost(): sum over a cost breakdown
  - compute_diagnostic_margin(): revenue - delivery_cost
  - break_even_diagnostics(): how many diagnostics to cover fixed cost
  - kill_switch_active(): True when margin < PAUSE_MARGIN after N=3
  - PricingResult dataclass with full audit-ready fields

Phase 3+: per-diagnostic config + real LLM token tracking.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from statistics import median

# ── Phase 0 (preserved) ────────────────────────────────────────────────────
CONTINUE_MARGIN = Decimal("0.60")  # spec L330
PAUSE_MARGIN = Decimal("0.50")     # spec L331
COST_OVER_PRICE = Decimal("0.50")  # spec L331


@dataclass(frozen=True)
class PricingDecision:
    """Outcome of the pricing review. `action` is one of: continue, reduce,
    raise, stop."""
    median_cost: Decimal
    median_price: Decimal
    median_margin: Decimal
    action: str  # continue | reduce | raise | stop
    reason: str


def review_pricing(
    delivered: Sequence[tuple[Decimal, Decimal]],
) -> PricingDecision:
    """Review a sequence of (direct_cost, price) tuples from completed
    diagnostics. Returns the decision + the median metrics."""
    if not delivered:
        raise ValueError("at least one (cost, price) tuple is required")
    costs = [c for c, _ in delivered]
    prices = [p for _, p in delivered]
    median_cost = median(costs)
    median_price = median(prices)
    if median_price == 0:
        raise ValueError("price must be > 0")
    median_margin = (median_price - median_cost) / median_price

    if median_margin >= CONTINUE_MARGIN:
        return PricingDecision(
            median_cost=median_cost,
            median_price=median_price,
            median_margin=median_margin,
            action="continue",
            reason=f"margin {median_margin:.2%} >= {CONTINUE_MARGIN:.0%}",
        )
    if median_margin < PAUSE_MARGIN or median_cost > median_price * COST_OVER_PRICE:
        return PricingDecision(
            median_cost=median_cost,
            median_price=median_price,
            median_margin=median_margin,
            action="stop",
            reason=(
                f"margin {median_margin:.2%} < {PAUSE_MARGIN:.0%} or "
                f"median cost {median_cost} > {COST_OVER_PRICE:.0%} of price"
            ),
        )
    return PricingDecision(
        median_cost=median_cost,
        median_price=median_price,
        median_margin=median_margin,
        action="raise" if median_margin < CONTINUE_MARGIN else "reduce",
        reason=(
            f"margin {median_margin:.2%} between {PAUSE_MARGIN:.0%} and "
            f"{CONTINUE_MARGIN:.0%}; consider raising price or reducing scope"
        ),
    )


# ── Phase 2 (additive) ────────────────────────────────────────────────────
# Per spec Section 3: flat ฿4,900 per diagnostic. Single price across all
# Phase 2 internal proof runs. Phase 3+ may add per-tier pricing.
PRICE_PER_DIAGNOSTIC_THB = Decimal("4900")

# Phase 7+ tier packaging. 17% annual discount (≈ 2 months free). Add-on
# but does NOT change review_pricing() (Phase 2 kill-switch signal) so
# the existing pricing model is untouched.
TIERS: dict[str, Decimal] = {
    "diagnostic": Decimal("4900"),
    "pilot": Decimal("29000"),
    "retainer": Decimal("59000"),
}
ANNUAL_DISCOUNT_PCT = Decimal("0.17")


def annual_price(monthly: Decimal) -> Decimal:
    """Apply 17% annual discount to a monthly price, quantized to ฿1."""
    return (monthly * 12 * (1 - ANNUAL_DISCOUNT_PCT)).quantize(Decimal("1"))


# Deterministic per-unit cost table (spec L327-331). Internal proof, so we
# use a fixed table. Phase 3+ replaces with real LLM token tracking.
COST_TABLE: dict[str, Decimal] = {
    "llm_input_tokens": Decimal("0.000003"),    # ฿ per token (Sonnet-tier)
    "llm_output_tokens": Decimal("0.000015"),
    "labor_minutes": Decimal("50"),             # ฿3,000/hr internal rate
    "shopify_api_call": Decimal("0.50"),
}


@dataclass(frozen=True)
class CostBreakdown:
    """Per-diagnostic cost in THB. All fields optional; zero defaults."""
    llm_input_tokens: int = 0
    llm_output_tokens: int = 0
    labor_minutes: Decimal = Decimal("0")
    shopify_api_call: int = 0

    def total(self) -> Decimal:
        return (
            Decimal(self.llm_input_tokens) * COST_TABLE["llm_input_tokens"]
            + Decimal(self.llm_output_tokens) * COST_TABLE["llm_output_tokens"]
            + self.labor_minutes * COST_TABLE["labor_minutes"]
            + Decimal(self.shopify_api_call) * COST_TABLE["shopify_api_call"]
        )


@dataclass(frozen=True)
class PricingResult:
    """Per-diagnostic pricing result. `margin` is `price - delivery_cost` in
    THB. `kill_signal` is True iff this diagnostic would push median margin
    below PAUSE_MARGIN over a recent window of completed diagnostics."""
    price_thb: Decimal
    delivery_cost_thb: Decimal
    margin_thb: Decimal
    margin_pct: Decimal
    kill_signal: bool
    reason: str

    def to_audit_metadata(self) -> dict:
        """Shape for the pricing.margin_computed / pricing.kill_signal audit event."""
        return {
            "price_thb": str(self.price_thb),
            "delivery_cost_thb": str(self.delivery_cost_thb),
            "margin_thb": str(self.margin_thb),
            "margin_pct": str(self.margin_pct),
            "kill_signal": self.kill_signal,
            "reason": self.reason,
        }


def compute_delivery_cost(breakdown: CostBreakdown) -> Decimal:
    """Sum the per-diagnostic cost. Pure function, deterministic."""
    return breakdown.total()


def compute_diagnostic_margin(
    breakdown: CostBreakdown,
    price_thb: Decimal = PRICE_PER_DIAGNOSTIC_THB,
) -> PricingResult:
    """Compute the per-diagnostic margin. `kill_signal` is per-diagnostic only
    when the delivery cost exceeds the price (negative margin). For aggregate
    kill switch, see `kill_switch_active()`."""
    cost = compute_delivery_cost(breakdown)
    margin_thb = price_thb - cost
    if price_thb == 0:
        raise ValueError("price_thb must be > 0")
    margin_pct = margin_thb / price_thb
    kill = margin_thb < 0
    return PricingResult(
        price_thb=price_thb,
        delivery_cost_thb=cost,
        margin_thb=margin_thb,
        margin_pct=margin_pct,
        kill_signal=kill,
        reason=(
            f"delivery_cost {cost} > price {price_thb}; per-diagnostic loss"
            if kill
            else f"margin {margin_pct:.2%} ({margin_thb} THB)"
        ),
    )


def break_even_diagnostics(
    fixed_cost_thb: Decimal,
    variable_cost_thb: Decimal,
    price_thb: Decimal = PRICE_PER_DIAGNOSTIC_THB,
) -> Decimal:
    """Number of diagnostics needed to cover `fixed_cost_thb` at a given
    `variable_cost_thb` per diagnostic. The diagnostic-based break-even
    formula:

        n* = fixed_cost / (price - variable_cost)

    Returns +Infinity when price <= variable_cost (the offer cannot break even).
    Returns 0 when fixed_cost is 0."""
    if fixed_cost_thb <= 0:
        return Decimal("0")
    contribution = price_thb - variable_cost_thb
    if contribution <= 0:
        return Decimal("Infinity")
    # Round up to the next whole diagnostic — a fractional diagnostic is
    # not a real customer.
    import math
    return Decimal(math.ceil(fixed_cost_thb / contribution))


def kill_switch_active(
    recent_margins_pct: Sequence[Decimal],
    threshold: Decimal = PAUSE_MARGIN,
    min_samples: int = 3,
) -> bool:
    """True iff we have at least `min_samples` completed diagnostics AND the
    median margin is below `threshold`. Hard stop semantics per spec HR-15.

    **Why min_samples=3 (warm-up + noise filter)**

    A single diagnostic's margin is noisy: a one-off prompt that used more
    output tokens than the COST_TABLE estimate, a flaky external API call
    that retried, or an unusually long labour session. With only 1-2 samples,
    a transient spike would arm the kill switch and freeze the offer
    pipeline. With 3 samples, the MEDIAN over the 3 absorbs a single outlier
    (1 bad + 2 good -> median is the middle good value; offer stays open).
    Two bad in a row (median = bad) still arms the switch.

    This is the standard "warm-up + noise filter" pattern for SLO-style
    signals: 3 is the smallest window that rejects 1-of-3 outliers while
    still reacting to 2-of-3 sustained bad margins.

    Empty / insufficient history: False (no kill). The first two paid
    diagnostics are explicitly allowed to land at any margin without
    triggering a hard stop. By the third diagnostic, a sustained bad margin
    will arm the switch.

    Phase 3+ tuning: if real customer data shows the 3-sample window is
    too eager (kill false-positive) or too lazy (kill false-negative),
    adjust `min_samples` here. The constant lives in one place on
    purpose — changing it is a deliberate policy decision, not a hot fix.
    """
    if len(recent_margins_pct) < min_samples:
        return False
    return median(recent_margins_pct) < threshold
