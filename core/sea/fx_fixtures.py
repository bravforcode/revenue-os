"""
core/sea/fx_fixtures.py — pinned FX rates (Phase 1+).

Spec L123, Phase 1+ decision: no live API. Rates are module-level constants
that the report writer reads directly. Phase 3 replaces with Bank of Thailand
API or Open Exchange Rates.

Staleness policy (spec L123-125): stale rates trigger FX stale warning but do
NOT block the go decision for synthetic fixtures. For Phase 3+ production
diagnostics, FxResolver in core/sea/currency.py will assert fresh.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from decimal import Decimal

# Pinned rates: units of TO per 1 FROM.
# Sourced from .env (FX_USD_THB, ...) so dev can override; fall back to
# module defaults below.
_DEFAULTS: dict[tuple[str, str], Decimal] = {
    ("USD", "THB"): Decimal("35.5"),
    ("EUR", "THB"): Decimal("38.2"),
    ("GBP", "THB"): Decimal("44.1"),
    ("USD", "SGD"): Decimal("1.34"),
    ("EUR", "SGD"): Decimal("1.44"),
    ("GBP", "SGD"): Decimal("1.73"),
    ("THB", "SGD"): Decimal("0.038"),
    ("THB", "USD"): Decimal("0.028"),
    ("SGD", "USD"): Decimal("0.75"),
    ("SGD", "EUR"): Decimal("0.69"),
    ("SGD", "GBP"): Decimal("0.58"),
}


def _from_env(from_cur: str, to_cur: str) -> Decimal | None:
    """Read FX_<FROM>_<TO> from env, e.g. FX_USD_THB. Returns None if missing."""
    val = os.getenv(f"FX_{from_cur}_{to_cur}")
    if val is None:
        return None
    try:
        return Decimal(val)
    except Exception:
        return None


def lookup(from_currency: str, to_currency: str) -> Decimal:
    """Returns the pinned rate. Same-currency returns 1.0.
    Falls back to module defaults if env override is missing.

    Raise KeyError if the pair is not in the table. The caller (decision
    engine) maps KeyError to Decision.BLOCKED per spec L123-125.
    """
    if from_currency == to_currency:
        return Decimal("1")
    rate = _from_env(from_currency, to_currency)
    if rate is not None:
        return rate
    if (from_currency, to_currency) in _DEFAULTS:
        return _DEFAULTS[(from_currency, to_currency)]
    raise KeyError(f"no pinned FX rate for {from_currency}->{to_currency}")


def list_pairs() -> list[tuple[str, str]]:
    """All currency pairs available in the fixture table. Used by the report
    writer to render a 'stale sources' section."""
    return list(_DEFAULTS.keys())


def fixture_observed_at() -> datetime:
    """When the fixture was 'observed' (loaded from env). Used for staleness."""
    return datetime.now(tz=timezone.utc)
