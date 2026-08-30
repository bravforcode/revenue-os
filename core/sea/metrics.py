"""
Deterministic metric engine. Spec L129-145 + L143-145.

The same canonical input, reporting currency, FX rates, and assumptions MUST
produce byte-equivalent metric output. Calculation code has no LLM or random
dependency; property tests and golden snapshots enforce this rule.

Formulas (verbatim from spec):
  landed_unit_cost = COGS + allocated_freight + allocated_duty
                     + nonrecoverable_import_tax
  landed_order_cost = Σ(quantity × landed_unit_cost)
                      + order_shipping_cost + packaging_cost
  payment_fee = (payment_rate × amount_collected) + payment_fixed_fee
  expected_return_cost = return_rate × (reverse_shipping
                    + restock_loss + refund_leakage)
  contribution = net_collected - landed_order_cost - payment_fee
                 - expected_return_cost - variable_ad_cost
  break_even_CAC = contribution_before_ad_cost
                   / attributed_order_count
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from schemas_pkg.sea_proof_to_profit import MetricSet

_ZERO = Decimal("0")


@dataclass(frozen=True)
class MetricInput:
    """Frozen bag of inputs. Same input → same output, byte-for-byte."""
    reporting_currency: str
    items: tuple[tuple[Decimal, Decimal], ...]  # (quantity, landed_unit_cost) per line
    order_shipping_cost: Decimal
    packaging_cost: Decimal
    payment_rate: Decimal      # e.g. 0.029 for 2.9%
    payment_fixed_fee: Decimal
    amount_collected: Decimal
    return_rate: Decimal       # e.g. 0.08 for 8%
    reverse_shipping: Decimal
    restock_loss: Decimal
    refund_leakage: Decimal
    net_collected: Decimal
    variable_ad_cost: Decimal
    contribution_before_ad_cost: Decimal
    attributed_order_count: int
    computed_at: datetime  # UTC, tz-aware

    def fingerprint(self) -> str:
        """SHA-256 hex of canonical JSON. Tests compare fingerprints to assert
        byte-equivalent output across runs."""
        canonical = json.dumps(
            {
                "reporting_currency": self.reporting_currency,
                "items": [(str(q), str(c)) for q, c in self.items],
                "order_shipping_cost": str(self.order_shipping_cost),
                "packaging_cost": str(self.packaging_cost),
                "payment_rate": str(self.payment_rate),
                "payment_fixed_fee": str(self.payment_fixed_fee),
                "amount_collected": str(self.amount_collected),
                "return_rate": str(self.return_rate),
                "reverse_shipping": str(self.reverse_shipping),
                "restock_loss": str(self.restock_loss),
                "refund_leakage": str(self.refund_leakage),
                "net_collected": str(self.net_collected),
                "variable_ad_cost": str(self.variable_ad_cost),
                "contribution_before_ad_cost": str(self.contribution_before_ad_cost),
                "attributed_order_count": self.attributed_order_count,
                "computed_at": self.computed_at.isoformat(),
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute(inp: MetricInput) -> MetricSet:
    """Pure function. Same input → same output, byte-for-byte.

    No LLM. No random. No IO. The fingerprint is part of the output so callers
    can detect tampering or input drift across runs.
    """
    # landed_order_cost = Σ(quantity × landed_unit_cost) + order_shipping_cost + packaging_cost
    landed_order_cost = sum(
        (q * unit for q, unit in inp.items),
        _ZERO,
    ) + inp.order_shipping_cost + inp.packaging_cost

    # payment_fee = (payment_rate × amount_collected) + payment_fixed_fee
    payment_fee = (inp.payment_rate * inp.amount_collected) + inp.payment_fixed_fee

    # expected_return_cost = return_rate × (reverse_shipping + restock_loss + refund_leakage)
    expected_return_cost = inp.return_rate * (
        inp.reverse_shipping + inp.restock_loss + inp.refund_leakage
    )

    # contribution = net_collected - landed_order_cost - payment_fee
    #                - expected_return_cost - variable_ad_cost
    contribution = (
        inp.net_collected
        - landed_order_cost
        - payment_fee
        - expected_return_cost
        - inp.variable_ad_cost
    )

    # break_even_CAC = contribution_before_ad_cost / attributed_order_count
    if inp.attributed_order_count <= 0:
        # spec L140-141: division by zero is undefined; we use None
        # (Pydantic-friendly) to signal "blocked / not applicable". The
        # decision engine maps None to Decision.BLOCKED.
        break_even_cac: Decimal | None = None
    else:
        break_even_cac = inp.contribution_before_ad_cost / Decimal(inp.attributed_order_count)

    # Per-line landed_unit_cost is reported for transparency (first item,
    # or zero when there are no items). This is a display hint, not a calc.
    landed_unit_cost = inp.items[0][1] if inp.items else _ZERO

    return MetricSet(
        reporting_currency=inp.reporting_currency,
        landed_unit_cost=landed_unit_cost,
        landed_order_cost=landed_order_cost,
        payment_fee=payment_fee,
        expected_return_cost=expected_return_cost,
        contribution=contribution,
        break_even_cac=break_even_cac,
        computed_at=inp.computed_at,
        input_fingerprint=inp.fingerprint(),
    )


def unit_cost(
    cogs: Decimal,
    allocated_freight: Decimal,
    allocated_duty: Decimal,
    nonrecoverable_import_tax: Decimal,
) -> Decimal:
    """Spec L130-131: landed_unit_cost = COGS + allocated_freight + allocated_duty
    + nonrecoverable_import_tax."""
    return cogs + allocated_freight + allocated_duty + nonrecoverable_import_tax


def now_utc() -> datetime:
    return datetime.now(tz=UTC)
