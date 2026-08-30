"""
test_sea_fx_fixtures.py — pinned FX rate table.

Spec L123: Phase 1+ uses pinned fixtures, no live API. Module-level dict
reads from FX_<FROM>_<TO> env vars with module defaults.
"""
from __future__ import annotations

import os
from decimal import Decimal

import pytest

from revenue_os.core.sea.fx_fixtures import lookup, list_pairs, fixture_observed_at
from revenue_os.core.sea.currency import assert_iso4217


def test_lookup_same_currency_returns_one():
    assert lookup("THB", "THB") == Decimal("1")
    assert lookup("USD", "USD") == Decimal("1")


def test_lookup_known_pair_returns_module_default():
    val = lookup("USD", "THB")
    assert val == Decimal("35.5")


def test_lookup_env_override_takes_precedence():
    os.environ["FX_USD_THB"] = "99.9"
    try:
        val = lookup("USD", "THB")
        assert val == Decimal("99.9")
    finally:
        del os.environ["FX_USD_THB"]


def test_lookup_unknown_pair_raises_keyerror():
    with pytest.raises(KeyError):
        lookup("JPY", "THB")  # not in the fixture table


def test_list_pairs_includes_major_pairs():
    pairs = list_pairs()
    assert ("USD", "THB") in pairs
    assert ("EUR", "SGD") in pairs
    assert ("SGD", "USD") in pairs


def test_fixture_observed_at_is_utc():
    ts = fixture_observed_at()
    assert ts.tzinfo is not None
    assert ts.utcoffset().total_seconds() == 0


def test_all_rates_are_positive():
    for frm, to in list_pairs():
        rate = lookup(frm, to)
        assert rate > 0, f"{frm}->{to} rate must be positive"
        assert_iso4217(frm)
        assert_iso4217(to)
