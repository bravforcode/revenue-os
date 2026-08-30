"""
Currency + FX policy. ISO 4217 alpha-3 only (HR_25).

Spec L122-125: "All monetary values carry an ISO 4217 currency code. The report
declares a `reporting_currency`, stores the source currency and timestamped FX
rate for each conversion, and uses UTC for every timestamp. Missing or expired
FX data blocks a go decision rather than silently using a guessed rate."

Freshness for FX: see core/sea/freshness.py (24h default for live read-only,
7d for pinned fixture rates).
"""
from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal


class InvalidCurrencyCode(ValueError):
    """Raised when a currency code is not ISO 4217 alpha-3."""


def assert_iso4217(code: str) -> str:
    """Spec L122, L380, L397: ISO 4217 alpha-3 only. Returns the code unchanged
    so callers can use `normalized = assert_iso4217(user_input)`."""
    if not isinstance(code, str) or len(code) != 3 or not code.isalpha() or not code.isupper():
        raise InvalidCurrencyCode(f"currency must be ISO 4217 alpha-3, got {code!r}")
    return code


class FxRateMissing(Exception):
    """Raised when an FX conversion is requested but no rate is available."""


class FxRateStale(Exception):
    """Raised when an FX rate exists but is past the configured max age."""

    def __init__(self, pair: str, observed_at: datetime, max_age_hours: int):
        self.pair = pair
        self.observed_at = observed_at
        self.max_age_hours = max_age_hours
        super().__init__(
            f"FX rate {pair} is stale (observed {observed_at.isoformat()}, "
            f"max age {max_age_hours}h)"
        )


def assert_utc(value: datetime) -> datetime:
    """HR_25: every timestamp is timezone-aware UTC."""
    if not isinstance(value, datetime):
        raise TypeError("expected datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware (HR_25)")
    if value.utcoffset().total_seconds() != 0:
        raise ValueError("timestamp must be UTC (HR_25)")
    return value


def now_utc() -> datetime:
    """Single helper so tests can monkey-patch the clock if needed."""
    return datetime.now(tz=UTC)


class FxResolver:
    """Looks up FX rates from a source provider. Pinned for Phase 0/1/2;
    live source in Phase 3+. The provider is just a callable that returns
    an FxRate or raises FxRateMissing — kept here as a protocol for tests."""

    def __init__(self, max_age_hours: int = 24):
        self.max_age_hours = max_age_hours

    def lookup(
        self,
        from_currency: str,
        to_currency: str,
        observed_at: datetime,
    ) -> Decimal:
        """Returns the rate. Provider implementations override this in services/sea/.

        Pure-Python reference implementation: if from == to, returns 1.0.
        For a real provider, use services/sea/fx_provider.py.
        """
        assert_iso4217(from_currency)
        assert_iso4217(to_currency)
        assert_utc(observed_at)
        if from_currency == to_currency:
            return Decimal("1")
        raise FxRateMissing(
            f"no FX rate for {from_currency}->{to_currency} at {observed_at.isoformat()}"
        )

    def assert_fresh(self, observed_at: datetime, now: datetime | None = None) -> None:
        if now is None:
            now = now_utc()
        age_hours = (now - observed_at).total_seconds() / 3600.0
        if age_hours > self.max_age_hours:
            raise FxRateStale(
                pair="?",
                observed_at=observed_at,
                max_age_hours=self.max_age_hours,
            )
