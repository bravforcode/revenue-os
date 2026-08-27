"""
Tests for Campaign Management API.
"""
from __future__ import annotations

import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from uuid import uuid4

from graxia.packages.revenue_os.services.auth_service import create_token_pair, UserRole


def _make_headers(role: str = "admin") -> dict:
    tokens = create_token_pair("test-user-id", "test@test.com", role)
    return {"Authorization": f"Bearer {tokens['access_token']}"}


class TestCampaignSerialize:
    def test_serialize_campaign(self):
        from graxia.packages.revenue_os.api.campaigns import _serialize
        from unittest.mock import MagicMock
        c = MagicMock()
        c.id = uuid4()
        c.name = "Test Campaign"
        c.slug = "test-campaign"
        # status is a StrEnum-like with .value
        status_mock = MagicMock()
        status_mock.value = "active"
        status_mock.__str__ = lambda s: "active"
        c.status = status_mock
        c.objective = "lead_to_sale"
        c.target_audience = "SMBs"
        c.offer_angle = "pain-first"
        c.primary_cta = "Buy now"
        c.budget_cents = 100000
        c.spend_cents = 50000
        c.target_revenue_cents = 500000
        c.actual_revenue_cents = 200000
        c.utm_source = "tiktok"
        c.utm_medium = "organic"
        c.utm_campaign = "summer"
        c.product_id = uuid4()
        c.paused_reason = None
        c.start_date = None
        c.end_date = None
        c.created_at = MagicMock(isoformat=lambda: "2026-01-01T00:00:00")
        c.updated_at = MagicMock(isoformat=lambda: "2026-01-01T00:00:00")
        result = _serialize(c)
        assert result["name"] == "Test Campaign"
        assert result["budget_cents"] == 100000
        assert result["utm_source"] == "tiktok"


class TestCampaignSchemas:
    def test_campaign_create_schema(self):
        from graxia.packages.revenue_os.api.campaigns import CampaignCreate
        c = CampaignCreate(name="Test", budget_cents=50000)
        assert c.name == "Test"
        assert c.budget_cents == 50000
        assert c.objective == "lead_to_sale"

    def test_campaign_update_schema(self):
        from graxia.packages.revenue_os.api.campaigns import CampaignUpdate
        c = CampaignUpdate(name="Updated")
        assert c.name == "Updated"
        assert c.budget_cents is None  # unset

    def test_campaign_status_update(self):
        from graxia.packages.revenue_os.api.campaigns import CampaignStatusUpdate
        s = CampaignStatusUpdate(status="active")
        assert s.status == "active"
