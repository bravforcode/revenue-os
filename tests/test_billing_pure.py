"""No-DB unit tests for the _get_stripe_secret_key helper in billing_service.

Covers all 4 branches of the module-level helper:
  1. STRIPE_SECRET_KEY set → returned
  2. STRIPE_API_KEY set (and STRIPE_SECRET_KEY unset) → returned
  3. APP_ENV=production and no key set → RuntimeError
  4. APP_ENV != production and no key set → "sk_test_placeholder"

Separate file from test_billing.py so it stays in the no-DB CI subset
(does not require Postgres / Redis).
"""
from __future__ import annotations

import pytest

from revenue_os.services.billing_service import _get_stripe_secret_key


def test_get_stripe_secret_key_prefers_STRIPE_SECRET_KEY(monkeypatch):
    """When both keys are set, STRIPE_SECRET_KEY wins."""
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_primary")
    monkeypatch.setenv("STRIPE_API_KEY", "sk_live_secondary")

    assert _get_stripe_secret_key() == "sk_live_primary"


def test_get_stripe_secret_key_falls_back_to_STRIPE_API_KEY(monkeypatch):
    """When only STRIPE_API_KEY is set, it is returned as the fallback."""
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.setenv("STRIPE_API_KEY", "sk_live_legacy")

    assert _get_stripe_secret_key() == "sk_live_legacy"


def test_get_stripe_secret_key_raises_in_production_when_unset(monkeypatch):
    """APP_ENV=production with no key must raise RuntimeError."""
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("STRIPE_API_KEY", raising=False)
    monkeypatch.setenv("APP_ENV", "production")

    with pytest.raises(RuntimeError, match="STRIPE_SECRET_KEY must be set in production"):
        _get_stripe_secret_key()


def test_get_stripe_secret_key_returns_placeholder_in_dev_when_unset(monkeypatch):
    """Non-production env with no key returns the dev placeholder."""
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("STRIPE_API_KEY", raising=False)
    monkeypatch.setenv("APP_ENV", "development")

    assert _get_stripe_secret_key() == "sk_test_placeholder"


def test_get_stripe_secret_key_treats_empty_string_as_unset(monkeypatch):
    """Empty STRIPE_SECRET_KEY is falsy via `or`; falls through to STRIPE_API_KEY."""
    monkeypatch.setenv("STRIPE_SECRET_KEY", "")
    monkeypatch.setenv("STRIPE_API_KEY", "sk_live_fallback")

    assert _get_stripe_secret_key() == "sk_live_fallback"
