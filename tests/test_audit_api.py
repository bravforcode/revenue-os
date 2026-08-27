"""
Tests for Audit Log API.
"""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock
from uuid import uuid4


class TestAuditSerialize:
    def test_serialize(self):
        from graxia.packages.revenue_os.api.audit_log import _serialize
        a = MagicMock()
        a.id = uuid4()
        a.event_type = "order.created"
        a.object_type = "order"
        a.object_id = uuid4()
        a.message = "Order created successfully"
        a.metadata_ = {"platform": "shopee"}
        a.created_at = MagicMock(isoformat=lambda: "2026-01-01T00:00:00")
        result = _serialize(a)
        assert result["event_type"] == "order.created"
        assert result["metadata"]["platform"] == "shopee"
