"""
Tests for WebSocket real-time notifications.
"""
from __future__ import annotations

import asyncio
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

from graxia.packages.revenue_os.core.notifications import (
    ConnectionManager,
    CHANNELS,
    ALL_CHANNELS,
    get_notification_manager,
    publish_order_event,
    publish_approval_event,
    publish_payment_event,
    publish_dead_letter_event,
)
from graxia.packages.revenue_os.services.auth_service import (
    _seed_admin,
    _users_db,
    create_access_token,
)


@pytest.fixture(autouse=True)
def _reset_manager():
    """Reset the global singleton between tests."""
    import graxia.packages.revenue_os.core.notifications as mod
    mod._manager = None
    yield
    mod._manager = None


class TestChannelDefinitions:
    """Test channel constants."""

    def test_expected_channels_exist(self):
        assert "orders" in CHANNELS
        assert "approvals" in CHANNELS
        assert "payments" in CHANNELS
        assert "dead_letters" in CHANNELS
        assert "system" in CHANNELS

    def test_all_channels_matches_keys(self):
        assert set(ALL_CHANNELS) == set(CHANNELS.keys())

    def test_channel_descriptions_are_strings(self):
        for ch, desc in CHANNELS.items():
            assert isinstance(desc, str)
            assert len(desc) > 5


class TestConnectionManager:
    """Test WebSocket ConnectionManager."""

    @pytest.fixture
    def manager(self):
        return ConnectionManager()

    @pytest.fixture
    def mock_ws(self):
        ws = AsyncMock()
        ws.send_text = AsyncMock()
        ws.send_json = AsyncMock()
        ws.accept = AsyncMock()
        ws.close = AsyncMock()
        return ws

    @pytest.fixture
    def mock_ws2(self):
        ws = AsyncMock()
        ws.send_text = AsyncMock()
        ws.send_json = AsyncMock()
        ws.accept = AsyncMock()
        ws.close = AsyncMock()
        return ws

    def test_initial_state(self, manager):
        assert manager.active_connections == 0
        assert manager.active_users == 0

    @pytest.mark.asyncio
    async def test_connect(self, manager, mock_ws):
        await manager.connect(mock_ws, "user_1", ["orders"])
        mock_ws.accept.assert_called_once()
        assert manager.active_connections == 1
        assert manager.active_users == 1

    @pytest.mark.asyncio
    async def test_connect_multiple_channels(self, manager, mock_ws):
        await manager.connect(mock_ws, "user_1", ["orders", "approvals"])
        assert manager.active_connections == 2

    @pytest.mark.asyncio
    async def test_disconnect(self, manager, mock_ws):
        await manager.connect(mock_ws, "user_1", ["orders"])
        assert manager.active_connections == 1

        await manager.disconnect(mock_ws, "user_1")
        assert manager.active_connections == 0
        assert manager.active_users == 0

    @pytest.mark.asyncio
    async def test_broadcast(self, manager, mock_ws):
        await manager.connect(mock_ws, "user_1", ["orders"])

        sent = await manager.broadcast("orders", {"type": "order.created", "id": "123"})
        assert sent == 1
        mock_ws.send_text.assert_called_once()

        # Verify message format
        call_args = mock_ws.send_text.call_args[0][0]
        msg = json.loads(call_args)
        assert msg["channel"] == "orders"
        assert msg["data"]["type"] == "order.created"
        assert "timestamp" in msg

    @pytest.mark.asyncio
    async def test_broadcast_wrong_channel(self, manager, mock_ws):
        """User subscribed to 'orders' shouldn't get 'payments' messages."""
        await manager.connect(mock_ws, "user_1", ["orders"])

        sent = await manager.broadcast("payments", {"type": "payment.received"})
        assert sent == 0
        mock_ws.send_text.assert_not_called()

    @pytest.mark.asyncio
    async def test_broadcast_to_specific_user(self, manager, mock_ws, mock_ws2):
        await manager.connect(mock_ws, "user_1", ["orders"])
        await manager.connect(mock_ws2, "user_2", ["orders"])

        sent = await manager.broadcast("orders", {"type": "test"}, user_id="user_1")
        assert sent == 1
        mock_ws.send_text.assert_called_once()
        mock_ws2.send_text.assert_not_called()

    @pytest.mark.asyncio
    async def test_broadcast_dead_connection_cleanup(self, manager, mock_ws):
        await manager.connect(mock_ws, "user_1", ["orders"])

        # Make send_text raise (simulates dead connection)
        mock_ws.send_text.side_effect = Exception("Connection closed")

        sent = await manager.broadcast("orders", {"type": "test"})
        assert sent == 0
        # Dead connection should be cleaned up
        assert manager.active_connections == 0

    @pytest.mark.asyncio
    async def test_multiple_users_same_channel(self, manager, mock_ws, mock_ws2):
        await manager.connect(mock_ws, "user_1", ["orders"])
        await manager.connect(mock_ws2, "user_2", ["orders"])

        sent = await manager.broadcast("orders", {"type": "order.created"})
        assert sent == 2

    @pytest.mark.asyncio
    async def test_broadcast_system(self, manager, mock_ws):
        await manager.connect(mock_ws, "user_1", ["system"])

        sent = await manager.broadcast_system("health.ok", "System healthy", severity="info")
        assert sent == 1

        call_args = mock_ws.send_text.call_args[0][0]
        msg = json.loads(call_args)
        assert msg["data"]["severity"] == "info"
        assert msg["data"]["message"] == "System healthy"


class TestNotificationManagerSingleton:
    """Test the global singleton."""

    def test_get_returns_same_instance(self):
        m1 = get_notification_manager()
        m2 = get_notification_manager()
        assert m1 is m2

    def test_singleton_resets(self):
        m1 = get_notification_manager()
        import graxia.packages.revenue_os.core.notifications as mod
        mod._manager = None
        m2 = get_notification_manager()
        assert m1 is not m2


class TestEventPublishers:
    """Test event publisher convenience functions."""

    @pytest.mark.asyncio
    async def test_publish_order_event(self):
        manager = get_notification_manager()
        mock_ws = AsyncMock()
        mock_ws.send_text = AsyncMock()
        await manager.connect(mock_ws, "user_1", ["orders"])

        await publish_order_event(
            event_type="order.created",
            order_id="ord_123",
            platform="shopee",
            status="processing",
            amount_cents=50000,
        )

        mock_ws.send_text.assert_called_once()
        call_args = mock_ws.send_text.call_args[0][0]
        msg = json.loads(call_args)
        assert msg["channel"] == "orders"
        assert msg["data"]["order_id"] == "ord_123"
        assert msg["data"]["amount_cents"] == 50000

    @pytest.mark.asyncio
    async def test_publish_approval_event(self):
        manager = get_notification_manager()
        mock_ws = AsyncMock()
        mock_ws.send_text = AsyncMock()
        await manager.connect(mock_ws, "user_1", ["approvals"])

        await publish_approval_event(
            event_type="approval.requested",
            approval_id="apr_456",
            requested_by="user@example.com",
            channel="line",
        )

        call_args = mock_ws.send_text.call_args[0][0]
        msg = json.loads(call_args)
        assert msg["channel"] == "approvals"
        assert msg["data"]["approval_id"] == "apr_456"

    @pytest.mark.asyncio
    async def test_publish_payment_event_matched(self):
        manager = get_notification_manager()
        mock_ws = AsyncMock()
        mock_ws.send_text = AsyncMock()
        await manager.connect(mock_ws, "user_1", ["payments"])

        await publish_payment_event(
            event_type="payment.confirmed",
            callback_id="cb_789",
            order_id="ord_123",
            matched=True,
        )

        call_args = mock_ws.send_text.call_args[0][0]
        msg = json.loads(call_args)
        assert msg["channel"] == "payments"

    @pytest.mark.asyncio
    async def test_publish_payment_event_unmatched(self):
        """Unmatched payments go to dead_letters channel."""
        manager = get_notification_manager()
        mock_ws = AsyncMock()
        mock_ws.send_text = AsyncMock()
        await manager.connect(mock_ws, "user_1", ["dead_letters"])

        await publish_payment_event(
            event_type="payment.unmatched",
            callback_id="cb_789",
            matched=False,
        )

        call_args = mock_ws.send_text.call_args[0][0]
        msg = json.loads(call_args)
        assert msg["channel"] == "dead_letters"

    @pytest.mark.asyncio
    async def test_publish_dead_letter_event(self):
        manager = get_notification_manager()
        mock_ws = AsyncMock()
        mock_ws.send_text = AsyncMock()
        await manager.connect(mock_ws, "user_1", ["dead_letters"])

        await publish_dead_letter_event(
            callback_id="dl_001",
            amount_cents=10000,
            reason="no_matching_order",
        )

        call_args = mock_ws.send_text.call_args[0][0]
        msg = json.loads(call_args)
        assert msg["channel"] == "dead_letters"
        assert msg["data"]["reason"] == "no_matching_order"


class TestJWTAuth:
    """Test JWT token generation for WebSocket auth."""

    def test_create_jwt_for_ws(self):
        _seed_admin()
        admin = list(_users_db.values())[0]
        token = create_access_token(admin["id"], admin["email"], admin["role"])
        assert len(token) > 50
        assert isinstance(token, str)

    def test_token_decode(self):
        from graxia.packages.revenue_os.services.auth_service import decode_token
        _seed_admin()
        admin = list(_users_db.values())[0]
        token = create_access_token(admin["id"], admin["email"], admin["role"])
        payload = decode_token(token)
        assert payload is not None
        assert payload["sub"] == admin["id"]
        assert payload["type"] == "access"
