"""
test_sea_currency_fx.py — spec L122-125 currency + FX policy (HR_25).

Missing or expired FX blocks a go decision rather than silently using a
guessed rate. ISO 4217 alpha-3 only.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from core.sea.currency import (
    FxRateMissing,
    FxRateStale,
    FxResolver,
    InvalidCurrencyCode,
    assert_iso4217,
    assert_utc,
)


def test_iso4217_valid():
    assert assert_iso4217("THB") == "THB"
    assert assert_iso4217("SGD") == "SGD"
    assert assert_iso4217("USD") == "USD"


@pytest.mark.parametrize("bad", ["thb", "TH", "THHB", "THB1", "12X", ""])
def test_iso4217_rejects(bad):
    with pytest.raises(InvalidCurrencyCode):
        assert_iso4217(bad)


def test_utc_required():
    aware = datetime(2026, 8, 30, tzinfo=timezone.utc)
    assert assert_utc(aware) is aware
    with pytest.raises(ValueError):
        assert_utc(datetime(2026, 8, 30))  # naive
    plus7 = timezone(timedelta(hours=7))
    with pytest.raises(ValueError):
        assert_utc(datetime(2026, 8, 30, tzinfo=plus7))


def test_missing_fx_raises_block_go_signal():
    r = FxResolver(max_age_hours=24)
    with pytest.raises(FxRateMissing):
        r.lookup("THB", "SGD", datetime(2026, 8, 30, tzinfo=timezone.utc))


def test_same_currency_returns_one():
    r = FxResolver()
    assert r.lookup("THB", "THB", datetime(2026, 8, 30, tzinfo=timezone.utc)) == Decimal("1")


def test_stale_rate_raises():
    r = FxResolver(max_age_hours=24)
    observed = datetime(2026, 8, 30, 0, 0, tzinfo=timezone.utc)
    now = observed + timedelta(hours=25)
    with pytest.raises(FxRateStale) as exc:
        r.assert_fresh(observed, now=now)
    assert exc.value.max_age_hours == 24
