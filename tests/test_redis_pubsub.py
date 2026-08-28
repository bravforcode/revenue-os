"""
Tests for Redis PubSub integration in the WebSocket ConnectionManager.

Tests verify:
  1. Cross-worker message delivery via Redis PubSub
  2. Source-node deduplication (skip messages from self)
  3. Fallback to in-memory when Redis is unavailable
  4. Graceful degradation on Redis failures
  5. Connection lifecycle (connect, disconnect, close)
"""
from __future__ import annotations

import asyncio
import json
import os
from unittest.mock import AsyncMock, MagicMock, patch, PropertyMock

import pytest

from graxia.packages.revenue_os.core.notifications import (
    ConnectionManager,
    CHANNELS,
    ALL_CHANNELS,
    REDIS_WS_PREFIX,
    get_notification_manager,
    publish_order_event,
)


@pytest.fixture(autouse=True)
def reset_manager():
    """Reset global notification manager between tests."""
    import graxia.packages.revenue_os.core.notifications as _mod
    _mod._manager = None
    yield
    _mod._manager = None


# ── In-memory tests (no Redis) ─────────────────────────────────────────────


class TestConnectionManagerInMemory:
    """Tests that verify local (in-memory) behavior works correctly."""

    @pytest.mark.asyncio
    async def test_connect_and_disconnect(self):
        """WebSocket connections are tracked and cleaned up."""
        manager = ConnectionManager()
        ws = AsyncMock()
        ws.accept = AsyncMock()

        await manager.connect(ws, "user-1", ["orders"])
        assert manager.active_connections == 1
        assert manager.active_users == 1

        await manager.disconnect(ws, "user-1")
        assert manager.active_connections == 0
        assert manager.active_users == 0

    @pytest.mark.asyncio
    async def test_broadcast_local_only(self):
        """Broadcast delivers to local connections when Redis is unavailable."""
        manager = ConnectionManager()
        manager._redis_healthy = False  # no Redis

        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["orders"])

        sent = await manager.broadcast("orders", {"type": "order.created"})
        assert sent == 1
        ws.send_text.assert_called_once()

        # Verify payload structure
        payload = json.loads(ws.send_text.call_args[0][0])
        assert payload["channel"] == "orders"
        assert payload["data"]["type"] == "order.created"
        assert "timestamp" in payload
        assert "_source_node" in payload

    @pytest.mark.asyncio
    async def test_subscriber_skips_source_node(self):
        """Subscriber loop skips messages from the same node."""
        manager = ConnectionManager()
        manager._node_id = "node-123"

        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["orders"])

        # Simulate a Redis PubSub message from this same node
        redis_message = {
            "type": "message",
            "data": json.dumps({
                "channel": "orders",
                "data": {"type": "order.created"},
                "_source_node": "node-123",  # same node
            }),
        }

        mock_pubsub = AsyncMock()
        mock_pubsub.get_message = AsyncMock(side_effect=[redis_message, None])
        manager._redis_pubsub = mock_pubsub
        manager._redis_healthy = True

        task = asyncio.create_task(manager._subscriber_loop())
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # Should NOT deliver (source node dedup)
        ws.send_text.assert_not_called()

    @pytest.mark.asyncio
    async def test_deliver_locally_from_other_node(self):
        """Redis subscriber delivers messages from other nodes."""
        manager = ConnectionManager()
        manager._node_id = "node-123"

        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["orders"])

        # Simulate a Redis message from a different node
        payload = {
            "channel": "orders",
            "data": {"type": "order.created"},
            "_source_node": "node-456",  # different node
        }
        sent = await manager._deliver_locally("orders", payload)
        assert sent == 1
        ws.send_text.assert_called_once()

    @pytest.mark.asyncio
    async def test_broadcast_user_filter(self):
        """Broadcast with user_id only sends to that user."""
        manager = ConnectionManager()
        manager._redis_healthy = False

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
        manager._redis_healthy = False

        ws_ok = AsyncMock()
        ws_ok.accept = AsyncMock()
        ws_dead = AsyncMock()
        ws_dead.accept = AsyncMock()
        ws_dead.send_text = AsyncMock(side_effect=Exception("closed"))

        await manager.connect(ws_ok, "user-1", ["orders"])
        await manager.connect(ws_dead, "user-2", ["orders"])

        sent = await manager.broadcast("orders", {"type": "test"})
        assert sent == 1
        assert manager.active_connections == 1

    def test_no_redis_by_default(self):
        """ConnectionManager starts without Redis when REDIS_URL is not set."""
        manager = ConnectionManager()
        assert manager._redis is None
        assert manager.redis_connected is False


# ── Redis PubSub tests (mocked Redis) ──────────────────────────────────────


class TestConnectionManagerRedis:
    """Tests that verify Redis PubSub integration behavior."""

    @pytest.mark.asyncio
    async def test_ensure_redis_connects_when_url_set(self):
        """_ensure_redis connects when REDIS_URL env var is set."""
        manager = ConnectionManager()

        mock_redis = AsyncMock()
        mock_redis.ping = AsyncMock()

        with patch.dict(os.environ, {"REDIS_URL": "redis://localhost:6379"}):
            with patch("redis.asyncio.from_url", return_value=mock_redis):
                result = await manager._ensure_redis()

        assert result is True
        assert manager._redis is mock_redis

    @pytest.mark.asyncio
    async def test_ensure_redis_fails_gracefully(self):
        """_ensure_redis returns False and marks unhealthy on failure."""
        manager = ConnectionManager()

        with patch.dict(os.environ, {"REDIS_URL": "redis://bad-host:6379"}):
            with patch("redis.asyncio.from_url", side_effect=Exception("connection refused")):
                result = await manager._ensure_redis()

        assert result is False
        assert manager._redis_healthy is False

    @pytest.mark.asyncio
    async def test_ensure_redis_skips_when_no_url(self):
        """_ensure_redis returns False when REDIS_URL is not set."""
        manager = ConnectionManager()
        # Make sure REDIS_URL is not set
        env = os.environ.copy()
        env.pop("REDIS_URL", None)
        with patch.dict(os.environ, env, clear=True):
            result = await manager._ensure_redis()
        assert result is False

    @pytest.mark.asyncio
    async def test_publishes_to_redis(self):
        """broadcast() publishes to Redis when connected."""
        manager = ConnectionManager()
        manager._redis_healthy = False  # skip auto-connect

        # Setup mock Redis
        mock_redis = AsyncMock()
        mock_redis.ping = AsyncMock()
        mock_redis.publish = AsyncMock()
        manager._redis = mock_redis
        manager._redis_healthy = True

        sent = await manager.broadcast("orders", {"type": "order.created"})
        # No local connections, but Redis publish should be called
        assert sent == 0
        mock_redis.publish.assert_called_once()

        # Verify published payload
        call_args = mock_redis.publish.call_args
        assert call_args[0][0] == f"{REDIS_WS_PREFIX}orders"
        payload = json.loads(call_args[0][1])
        assert payload["channel"] == "orders"
        assert payload["data"]["type"] == "order.created"
        assert payload["_source_node"] == manager._node_id

    @pytest.mark.asyncio
    async def test_redis_publish_failure_graceful(self):
        """broadcast() succeeds even if Redis publish fails."""
        manager = ConnectionManager()

        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["orders"])

        # Setup mock Redis that fails on publish
        mock_redis = AsyncMock()
        mock_redis.ping = AsyncMock()
        mock_redis.publish = AsyncMock(side_effect=Exception("redis down"))
        manager._redis = mock_redis
        manager._redis_healthy = True

        sent = await manager.broadcast("orders", {"type": "order.created"})
        assert sent == 1  # local delivery succeeded
        assert manager._redis_healthy is False  # marked unhealthy

    @pytest.mark.asyncio
    async def test_subscriber_loop_delivers_messages(self):
        """Subscriber loop delivers Redis messages to local connections."""
        manager = ConnectionManager()
        manager._node_id = "node-test"

        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["orders"])

        # Simulate a Redis PubSub message from another node
        redis_message = {
            "type": "message",
            "data": json.dumps({
                "channel": "orders",
                "data": {"type": "order.created", "order_id": "123"},
                "_source_node": "node-other",
            }),
        }

        # Mock the PubSub
        mock_pubsub = AsyncMock()
        # Return one message then None (timeout)
        mock_pubsub.get_message = AsyncMock(
            side_effect=[redis_message, None]
        )
        manager._redis_pubsub = mock_pubsub
        manager._redis_healthy = True

        # Run subscriber for a few iterations
        task = asyncio.create_task(manager._subscriber_loop())
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # Verify message was delivered locally
        ws.send_text.assert_called()
        payload = json.loads(ws.send_text.call_args[0][0])
        assert payload["data"]["type"] == "order.created"

    @pytest.mark.asyncio
    async def test_subscriber_skips_self_messages(self):
        """Subscriber loop skips messages from the same node."""
        manager = ConnectionManager()
        manager._node_id = "node-self"

        ws = AsyncMock()
        ws.accept = AsyncMock()
        await manager.connect(ws, "user-1", ["orders"])

        # Simulate a Redis PubSub message from THIS node
        redis_message = {
            "type": "message",
            "data": json.dumps({
                "channel": "orders",
                "data": {"type": "order.created"},
                "_source_node": "node-self",  # same node
            }),
        }

        mock_pubsub = AsyncMock()
        mock_pubsub.get_message = AsyncMock(
            side_effect=[redis_message, None]
        )
        manager._redis_pubsub = mock_pubsub
        manager._redis_healthy = True

        task = asyncio.create_task(manager._subscriber_loop())
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # Message should NOT be delivered locally
        ws.send_text.assert_not_called()

    @pytest.mark.asyncio
    async def test_close_cleans_up(self):
        """close() cancels subscriber and closes Redis."""
        manager = ConnectionManager()

        mock_redis = AsyncMock()
        manager._redis = mock_redis

        mock_pubsub = AsyncMock()
        manager._redis_pubsub = mock_pubsub

        # Create a real task (cancelled immediately)
        async def noop():
            await asyncio.sleep(999)
        task = asyncio.create_task(noop())
        manager._subscriber_task = task

        await manager.close()

        assert task.cancelled()
        mock_pubsub.unsubscribe.assert_called_once()
        mock_redis.close.assert_called_once()


# ── Cross-worker scenario test ─────────────────────────────────────────────


class TestCrossWorkerDelivery:
    """Simulates two workers sharing a Redis broker."""

    @pytest.mark.asyncio
    async def test_two_workers_receive_same_event(self):
        """When Worker A broadcasts, Worker B's connections receive it."""
        # Worker A
        worker_a = ConnectionManager()
        worker_a._node_id = "worker-a"
        worker_a._redis_healthy = False

        ws_a = AsyncMock()
        ws_a.accept = AsyncMock()
        await worker_a.connect(ws_a, "user-1", ["orders"])

        # Worker B
        worker_b = ConnectionManager()
        worker_b._node_id = "worker-b"
        worker_b._redis_healthy = False

        ws_b = AsyncMock()
        ws_b.accept = AsyncMock()
        await worker_b.connect(ws_b, "user-2", ["orders"])

        # Worker A broadcasts
        sent = await worker_a.broadcast("orders", {"type": "order.created", "order_id": "42"})
        assert sent == 1
        ws_a.send_text.assert_called_once()

        # Simulate what Worker B would receive from Redis:
        # Take the payload Worker A sent and deliver it to Worker B
        payload = json.loads(ws_a.send_text.call_args[0][0])
        await worker_b._deliver_locally("orders", payload)

        ws_b.send_text.assert_called_once()
        delivered_payload = json.loads(ws_b.send_text.call_args[0][0])
        assert delivered_payload["data"]["type"] == "order.created"
        assert delivered_payload["data"]["order_id"] == "42"
        assert delivered_payload["_source_node"] == "worker-a"

    @pytest.mark.asyncio
    async def test_worker_does_not_double_deliver_via_subscriber(self):
        """Worker A's subscriber skips its own broadcast from Redis."""
        worker_a = ConnectionManager()
        worker_a._node_id = "worker-a"
        worker_a._redis_healthy = False

        ws = AsyncMock()
        ws.accept = AsyncMock()
        await worker_a.connect(ws, "user-1", ["orders"])

        # Worker A broadcasts (delivers locally)
        await worker_a.broadcast("orders", {"type": "order.created"})
        assert ws.send_text.call_count == 1

        # Simulate Redis delivering Worker A's own message back
        own_payload = {
            "type": "message",
            "data": json.dumps({
                "channel": "orders",
                "data": {"type": "order.created"},
                "_source_node": "worker-a",  # same node
            }),
        }

        mock_pubsub = AsyncMock()
        mock_pubsub.get_message = AsyncMock(side_effect=[own_payload, None])
        worker_a._redis_pubsub = mock_pubsub
        worker_a._redis_healthy = True

        task = asyncio.create_task(worker_a._subscriber_loop())
        await asyncio.sleep(0.1)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

        # Should still be 1 (subscriber skipped own message)
        assert ws.send_text.call_count == 1
