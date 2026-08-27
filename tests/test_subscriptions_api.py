"""
Tests for Subscriptions Management API.
"""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock
from uuid import uuid4


class TestSubscriptionSerialize:
    def test_serialize(self):
        from graxia.packages.revenue_os.api.subscriptions import _serialize
        s = MagicMock()
        s.id = uuid4()
        s.customer_email = "test@test.com"
        s.plan = "growth"
        s.status = "active"
        s.price_cents = 149000
        s.currency = "THB"
        s.stripe_subscription_id = "sub_test123"
        s.current_period_end = MagicMock(isoformat=lambda: "2026-02-01T00:00:00")
        s.canceled_at = None
        s.created_at = MagicMock(isoformat=lambda: "2026-01-01T00:00:00")
        result = _serialize(s)
        assert result["plan"] == "growth"
        assert result["price_cents"] == 149000
        assert result["canceled_at"] is None


class TestPlanPrices:
    def test_plan_prices_exist(self):
        from graxia.packages.revenue_os.services.billing_service import PLAN_PRICES_CENTS
        assert "starter" in PLAN_PRICES_CENTS
        assert "growth" in PLAN_PRICES_CENTS
        assert "scale" in PLAN_PRICES_CENTS
        assert PLAN_PRICES_CENTS["starter"] == 49_900
        assert PLAN_PRICES_CENTS["growth"] == 149_000
        assert PLAN_PRICES_CENTS["scale"] == 490_000
