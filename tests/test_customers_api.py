"""
Tests for Customer Management API.
"""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock
from uuid import uuid4


class TestCustomerSerialize:
    def test_serialize(self):
        from graxia.packages.revenue_os.api.customers import _serialize
        c = MagicMock()
        c.id = uuid4()
        c.email = "test@test.com"
        c.name = "Test User"
        c.stripe_customer_id = "cus_test123"
        c.total_spent_cents = 25000
        c.first_purchase_at = MagicMock(isoformat=lambda: "2026-01-01T00:00:00")
        c.last_purchase_at = MagicMock(isoformat=lambda: "2026-01-15T00:00:00")
        c.tags = ["vip"]
        c.notes = "Important customer"
        c.created_at = MagicMock(isoformat=lambda: "2026-01-01T00:00:00")
        result = _serialize(c)
        assert result["email"] == "test@test.com"
        assert result["total_spent_cents"] == 25000
        assert result["tags"] == ["vip"]


class TestCustomerSchemas:
    def test_create_schema(self):
        from graxia.packages.revenue_os.api.customers import CustomerCreate
        c = CustomerCreate(email="new@test.com", name="New User")
        assert c.email == "new@test.com"
        assert c.name == "New User"

    def test_update_schema(self):
        from graxia.packages.revenue_os.api.customers import CustomerUpdate
        u = CustomerUpdate(name="Updated")
        assert u.name == "Updated"
        assert u.tags is None
