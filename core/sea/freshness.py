"""
Freshness policy. Spec L160-168:
  - orders/transactions: 24 hours for a live read-only decision
  - products/inventory: 7 days
  - shipping/payment rates: 7 days
  - market, tax, and legal assumptions: 30 days

Manual historical exports may support a historical baseline, but an expired
source cannot produce a current "go" recommendation. Reports show a visible
warning naming the stale source and the blocked metric.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

SourceType = Literal["orders", "products", "shipping_rates", "market_assumptions"]


# Spec L160-164
THRESHOLDS_HOURS: dict[SourceType, int] = {
    "orders": 24,
    "products": 24 * 7,        # 7 days
    "shipping_rates": 24 * 7,  # 7 days
    "market_assumptions": 24 * 30,  # 30 days
}


@dataclass(frozen=True)
class StalenessReport:
    """The result of a freshness check. Empty when fresh."""
    source: SourceType
    observed_at: datetime
    age_hours: float
    max_age_hours: int
    blocked_metrics: tuple[str, ...]

    @property
    def is_stale(self) -> bool:
        return self.age_hours > self.max_age_hours


def check(
    source: SourceType,
    observed_at: datetime,
    now: datetime,
    blocked_metrics: tuple[str, ...] = (),
) -> StalenessReport:
    """Returns a StalenessReport. is_stale is True when data is older than
    the source's max age. `blocked_metrics` is the list of metric keys that
    depend on this source (so the report can name them in the warning)."""
    if source not in THRESHOLDS_HOURS:
        raise ValueError(f"unknown source type: {source!r}")
    max_age_hours = THRESHOLDS_HOURS[source]
    age_hours = (now - observed_at).total_seconds() / 3600.0
    return StalenessReport(
        source=source,
        observed_at=observed_at,
        age_hours=age_hours,
        max_age_hours=max_age_hours,
        blocked_metrics=blocked_metrics,
    )


def is_stale(source: SourceType, observed_at: datetime, now: datetime) -> bool:
    """Convenience boolean."""
    return check(source, observed_at, now).is_stale
