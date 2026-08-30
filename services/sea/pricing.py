"""
Pricing service. Spec L327-331.

After three paid diagnostics, continue only if the target gross margin is at
least 60%; if it is below 50% or median direct cost is above 50% of price,
reduce scope, raise price, or stop the offer.

Phase 0: pure-Python policy + dataclass. Phase 2 wires the LLM/provider cost
tracking and the diagnostic queue.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from statistics import median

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
