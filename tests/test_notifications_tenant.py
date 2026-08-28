"""
Tests for WebSocket notification publishers wired into services,
tenant middleware, and tenant filtering in CRUD endpoints.
"""
from __future__ import annotations

import asyncio
import importlib
from unittest.mock import AsyncMock, patch, MagicMock
from uuid import uuid4

import pytest

from graxia.packages.revenue_os.core.notifications import (
    ConnectionManager,
    get_notification_manager,
    publish_order_event,
    publish_approval_event,
    publish_payment_event,
    publish_dead_letter_event,
    CHANNELS,
    ALL_CHANNELS,
)
from graxia.packages.revenue_os.core.tenant import (
    TenantContext,
    get_current_tenant,
    set_current_tenant,
    filter_by_tenant,
    set_tenant_on_instance,
)


# ── Notification Publisher Tests ────────────────────────────────────────────


class TestNotificationPublishers:
    """Test that publish functions correctly broadcast to ConnectionManager."""

    @pytest.fixture(autouse=True)
    def reset_manager(self):
        """Reset the global notification manager between tests."""
        import graxia.packages.revenue_os.core.notifications as _mod
        _mod._manager = None
        yield
        _mod._manager = None

    def test_channel_definitions(self):
        """All expected channels are defined."""
        assert "orders" in CHANNELS
        assert "approvals" in CHANNELS
        assert "payments" in CHANNELS
        assert "dead_letters" in CHANNELS
        assert "system" in CHANNELS
        assert set(ALL_CHANNELS) == set(CHANNELS.keys())

    @pytest.mark.asyncio
    async def test_manager_connect_disconnect(self):
        """ConnectionManager tracks connections correctly."""
        manager = ConnectionManager()
        ws = AsyncMock()
        ws.accept = AsyncMock()

        await manager.connect(ws, "user-1", ["orders", "approvals"])
        assert manager.active_connections == 2
        assert manager.active_users == 1

        await manager.disconnect(ws, "user-1")
        assert manager.active_connections == 0
        assert manager.active_users == 0

    @pytest.mark.asyncio
    async def test_broadcast_sends_to_subscribed_users(self):
        """Broadcast only sends to users subscribed to the channel."""
        manager = ConnectionManager()
        ws_orders = AsyncMock()
        ws_orders.accept = AsyncMock()
        ws_approvals = AsyncMock()
        ws_approvals.accept = AsyncMock()

        await manager.connect(ws_orders, "user-1", ["orders"])
        await manager.connect(ws_approvals, "user-2", ["approvals"])

        sent = await manager.broadcast("orders", {"type": "order.created"})
        assert sent == 1
        ws_orders.send_text.assert_called_once()
        ws_approvals.send_text.assert_not_called()

    @pytest.mark.asyncio
    async def test_broadcast_single_user(self):
        """Broadcast with user_id only sends to that user."""
        manager = ConnectionManager()
        ws1 = AsyncMock()
        ws1.accept = AsyncMock()
        ws2 = AsyncMock()
        ws2.accept = AsyncMock()

        await manager.connect(ws1, "user-1", ["orders"])
        await manager.connect(ws2, "user-2", ["orders"])

        sent = await manager.broadcast("orders", {"msg": "hi"}, user_id="user-1")
        assert sent == 1
        ws1.send_text.assert_called_once()
        ws2.send_text.assert_not_called()

    @pytest.mark.asyncio
    async def test_dead_connection_cleanup(self):
        """Dead connections are cleaned up on broadcast."""
        manager = ConnectionManager()
        ws_ok = AsyncMock()
        ws_ok.accept = AsyncMock()
        ws_dead = AsyncMock()
        ws_dead.accept = AsyncMock()
        ws_dead.send_text = AsyncMock(side_effect=Exception("connection closed"))

        await manager.connect(ws_ok, "user-1", ["orders"])
        await manager.connect(ws_dead, "user-2", ["orders"])

        sent = await manager.broadcast("orders", {"type": "test"})
        assert sent == 1  # only ws_ok received
        assert manager.active_connections == 1

    @pytest.mark.asyncio
    async def test_publish_order_event(self):
        """publish_order_event broadcasts to the orders channel."""
        manager = get_notification_manager()
        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["orders"])
    
        await publish_order_event(
            event_type="order.created",
            order_id="order-123",
            platform="shopee",
            status="processing",
            amount_cents=19950,
        )
    
        ws.send_text.assert_called_once()
        import json
        payload = json.loads(ws.send_text.call_args[0][0])
        assert payload["channel"] == "orders"
        assert payload["data"]["type"] == "order.created"
        assert payload["data"]["order_id"] == "order-123"

    @pytest.mark.asyncio
    async def test_publish_approval_event(self):
        """publish_approval_event broadcasts to the approvals channel."""
        manager = get_notification_manager()
        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["approvals"])
    
        await publish_approval_event(
            event_type="approval.approved",
            approval_id="approval-456",
            decision="approved",
            requested_by="chief_of_staff",
        )
    
        ws.send_text.assert_called_once()
        import json
        payload = json.loads(ws.send_text.call_args[0][0])
        assert payload["channel"] == "approvals"
        assert payload["data"]["decision"] == "approved"

    @pytest.mark.asyncio
    async def test_publish_payment_event_matched(self):
        """Matched payment goes to 'payments' channel."""
        manager = get_notification_manager()
        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["payments"])
    
        await publish_payment_event(
            event_type="payment.confirmed",
            callback_id="cb-789",
            order_id="order-123",
            amount_cents=50000,
            matched=True,
        )
    
        ws.send_text.assert_called_once()
        import json
        payload = json.loads(ws.send_text.call_args[0][0])
        assert payload["channel"] == "payments"

    @pytest.mark.asyncio
    async def test_publish_payment_event_unmatched(self):
        """Unmatched payment goes to 'dead_letters' channel."""
        manager = get_notification_manager()
        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["dead_letters"])
    
        await publish_payment_event(
            event_type="payment.unmatched",
            callback_id="cb-999",
            matched=False,
        )
    
        ws.send_text.assert_called_once()
        import json
        payload = json.loads(ws.send_text.call_args[0][0])
        assert payload["channel"] == "dead_letters"

    @pytest.mark.asyncio
    async def test_publish_dead_letter_event(self):
        """Dead letter event broadcasts to dead_letters channel."""
        manager = get_notification_manager()
        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["dead_letters"])
    
        await publish_dead_letter_event(
            callback_id="dl-001",
            amount_cents=10000,
            reason="no_matching_order",
        )
    
        ws.send_text.assert_called_once()
        import json
        payload = json.loads(ws.send_text.call_args[0][0])
        assert payload["channel"] == "dead_letters"
        assert payload["data"]["reason"] == "no_matching_order"


# ── Tenant Context Tests ───────────────────────────────────────────────────


class TestTenantContext:
    """Test tenant context, filtering, and instance tagging."""

    @pytest.fixture(autouse=True)
    def clear_tenant(self):
        set_current_tenant(None)
        yield
        set_current_tenant(None)

    def test_set_and_get_tenant(self):
        """Tenant context can be set and retrieved."""
        ctx = TenantContext(tenant_id="t-1", name="Acme", plan="pro")
        set_current_tenant(ctx)
        result = get_current_tenant()
        assert result is not None
        assert result.tenant_id == "t-1"
        assert result.name == "Acme"
        assert result.plan == "pro"

    def test_clear_tenant(self):
        """Tenant context can be cleared."""
        set_current_tenant(TenantContext(tenant_id="t-1"))
        assert get_current_tenant() is not None
        set_current_tenant(None)
        assert get_current_tenant() is None

    def test_feature_flags(self):
        """TenantContext feature flags work correctly."""
        ctx = TenantContext(
            tenant_id="t-1",
            feature_flags={"advanced_analytics": True, "multi_currency": False},
        )
        assert ctx.has_feature("advanced_analytics") is True
        assert ctx.has_feature("multi_currency") is False
        assert ctx.has_feature("nonexistent") is False

    def test_filter_by_tenant_with_context(self):
        """filter_by_tenant adds WHERE clause when tenant is set."""
        class MockModel:
            __tablename__ = "test_model"
            tenant_id = "col"

        set_current_tenant(TenantContext(tenant_id="t-42"))

        mock_query = MagicMock()
        mock_query.where = MagicMock(return_value="filtered_query")

        result = filter_by_tenant(mock_query, MockModel)
        mock_query.where.assert_called_once()
        assert result == "filtered_query"

    def test_filter_by_tenant_without_context(self):
        """filter_by_tenant is a no-op when no tenant is set."""
        class MockModel:
            __tablename__ = "test_model"
            tenant_id = "col"

        set_current_tenant(None)

        mock_query = MagicMock()
        result = filter_by_tenant(mock_query, MockModel)
        mock_query.where.assert_not_called()
        assert result == mock_query

    def test_filter_by_tenant_no_tenant_id_column(self):
        """filter_by_tenant is a no-op for non-tenant-aware models."""
        class MockModelNoTenant:
            __tablename__ = "no_tenant_model"

        set_current_tenant(TenantContext(tenant_id="t-1"))

        mock_query = MagicMock()
        result = filter_by_tenant(mock_query, MockModelNoTenant)
        mock_query.where.assert_not_called()
        assert result == mock_query

    def test_set_tenant_on_instance(self):
        """set_tenant_on_instance tags model instances with current tenant_id."""
        set_current_tenant(TenantContext(tenant_id="t-99"))

        class MockInstance:
            tenant_id = None

        instance = MockInstance()
        set_tenant_on_instance(instance)
        assert instance.tenant_id == "t-99"

    def test_set_tenant_on_instance_explicit(self):
        """set_tenant_on_instance uses explicit tenant_id when provided."""
        set_current_tenant(TenantContext(tenant_id="t-99"))

        class MockInstance:
            tenant_id = None

        instance = MockInstance()
        set_tenant_on_instance(instance, tenant_id="t-explicit")
        assert instance.tenant_id == "t-explicit"

    def test_set_tenant_on_instance_no_context_no_explicit(self):
        """set_tenant_on_instance is a no-op when no tenant is available."""
        set_current_tenant(None)

        class MockInstance:
            tenant_id = None

        instance = MockInstance()
        set_tenant_on_instance(instance)
        assert instance.tenant_id is None

    def test_set_tenant_on_non_aware_model(self):
        """set_tenant_on_instance is a no-op for models without tenant_id."""
        set_current_tenant(TenantContext(tenant_id="t-1"))

        class MockInstance:
            pass  # no tenant_id

        instance = MockInstance()
        set_tenant_on_instance(instance)  # should not raise
