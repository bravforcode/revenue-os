"""
Real-time Notification System
============================
WebSocket-based notification hub for the dashboard.

Channels:
  - "orders"      → new order created, status changed
  - "approvals"   → approval requested, approved, rejected
  - "payments"    → PromptPay confirmed, unmatched
  - "dead_letters"→ new unmatched callback
  - "system"      → health alerts, incidents

Architecture:
  - ConnectionManager tracks per-user WebSocket connections (local, per-worker)
  - Broadcasts are published to Redis PubSub for cross-worker delivery
  - Each worker subscribes to Redis and delivers to its local connections
  - Falls back to in-memory-only when Redis is unavailable (single-instance mode)
  - Dashboard subscribes via WS /ws/notifications?token=<jwt>

Redis channels:
  - revenue_os:ws:{channel} — one PubSub channel per notification channel
  - Messages carry the full JSON payload + metadata for routing

Security:
  - WS connections authenticated via JWT token (query param)
  - Channel-based filtering (users subscribe to specific channels)
"""
from __future__ import annotations

import asyncio
import json
import os
from datetime import datetime, timezone
from typing import Any, Optional

import structlog
from fastapi import WebSocket, WebSocketDisconnect

logger = structlog.get_logger()

# ── Channel definitions ────────────────────────────────────────────────────

CHANNELS = {
    "orders": "Order events (created, status changed)",
    "approvals": "Approval requests and decisions",
    "payments": "PromptPay payment confirmations",
    "dead_letters": "Unmatched payment callbacks",
    "system": "System health and incident alerts",
}

ALL_CHANNELS = list(CHANNELS.keys())

# Redis PubSub channel prefix
REDIS_WS_PREFIX = "revenue_os:ws:"


# ── Connection Manager ─────────────────────────────────────────────────────

class ConnectionManager:
    """Manages WebSocket connections grouped by user and channel.

    Broadcasts are published to Redis PubSub when available, enabling
    cross-worker delivery. Each worker subscribes to Redis and delivers
    received messages to its local connections.

    Usage:
        manager = ConnectionManager()
        await manager.connect(websocket, user_id="u123", channels=["orders", "approvals"])
        await manager.broadcast("orders", {"type": "order.created", "order_id": "..."})

    Redis PubSub:
        - Enabled when REDIS_URL env var is set
        - Lazy connection: Redis is connected on first broadcast
        - Falls back gracefully to in-memory if Redis is unavailable
    """

    def __init__(self):
        # user_id -> {channel -> set of WebSockets}
        self._connections: dict[str, dict[str, set[WebSocket]]] = {}
        self._lock = asyncio.Lock()
        # Redis PubSub for multi-worker scaling
        self._redis = None
        self._redis_pubsub = None
        self._redis_subscribed_channels: set[str] = set()
        self._subscriber_task: Optional[asyncio.Task] = None
        self._redis_healthy = True  # track health to avoid repeated failed reconnects
        self._node_id = os.getenv("WORKER_NODE_ID", f"node-{os.getpid()}")

    async def _ensure_redis(self) -> bool:
        """Lazily connect to Redis for PubSub. Returns True if connected."""
        if self._redis is not None:
            return True
        if not self._redis_healthy:
            return False

        redis_url = os.getenv("REDIS_URL")
        if not redis_url:
            self._redis_healthy = False
            return False

        try:
            import redis.asyncio as aioredis
            self._redis = aioredis.from_url(
                redis_url,
                decode_responses=True,
                socket_connect_timeout=3,
                socket_timeout=5,
            )
            await self._redis.ping()
            logger.info("ws_redis_connected", redis_url=redis_url, node_id=self._node_id)
            return True
        except Exception as exc:
            logger.warning("ws_redis_connect_failed", error=str(exc))
            self._redis = None
            self._redis_healthy = False
            return False

    async def _start_subscriber(self) -> None:
        """Start background Redis PubSub subscriber task."""
        if self._subscriber_task is not None and not self._subscriber_task.done():
            return
        # Clean up old completed task reference
        if self._subscriber_task is not None and self._subscriber_task.done():
            self._subscriber_task = None

        if not await self._ensure_redis():
            return

        try:
            self._redis_pubsub = self._redis.pubsub()
            await self._redis_pubsub.subscribe(
                *[f"{REDIS_WS_PREFIX}{ch}" for ch in ALL_CHANNELS]
            )
            self._redis_subscribed_channels = set(ALL_CHANNELS)

            self._subscriber_task = asyncio.create_task(
                self._subscriber_loop(),
                name=f"ws-subscriber-{self._node_id}",
            )
            logger.info(
                "ws_subscriber_started",
                node_id=self._node_id,
                channels=list(ALL_CHANNELS),
            )
        except Exception as exc:
            logger.warning("ws_subscriber_start_failed", error=str(exc))

    async def _subscriber_loop(self) -> None:
        """Background loop: receive messages from Redis and deliver locally."""
        try:
            while True:
                message = await self._redis_pubsub.get_message(
                    ignore_subscribe_messages=True,
                    timeout=1.0,
                )
                if message is None:
                    await asyncio.sleep(0.01)
                    continue

                if message["type"] != "message":
                    continue

                try:
                    payload_str = message["data"]
                    if isinstance(payload_str, bytes):
                        payload_str = payload_str.decode("utf-8")
                    payload = json.loads(payload_str)
                except (json.JSONDecodeError, TypeError) as exc:
                    logger.warning("ws_redis_parse_error", error=str(exc))
                    continue

                # Skip messages from this node (already delivered locally)
                source_node = payload.get("_source_node")
                if source_node == self._node_id:
                    continue

                channel = payload.get("channel", "")
                await self._deliver_locally(channel, payload)
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.warning("ws_subscriber_loop_error", error=str(exc))

    async def _deliver_locally(self, channel: str, payload: dict) -> int:
        """Deliver a pre-built payload to all local connections on a channel."""
        payload_str = json.dumps(payload, default=str)
        sent = 0
        dead: list[tuple[str, WebSocket]] = []

        async with self._lock:
            for uid, channels in self._connections.items():
                sockets = channels.get(channel, set())
                for ws in list(sockets):
                    try:
                        await ws.send_text(payload_str)
                        sent += 1
                    except Exception:
                        dead.append((uid, ws))

        for uid, ws in dead:
            await self.disconnect(ws, uid)

        return sent

    async def connect(
        self,
        websocket: WebSocket,
        user_id: str,
        channels: Optional[list[str]] = None,
    ) -> None:
        """Accept a WebSocket connection and subscribe to channels."""
        await websocket.accept()

        if channels is None:
            channels = ALL_CHANNELS

        async with self._lock:
            if user_id not in self._connections:
                self._connections[user_id] = {}
            for ch in channels:
                if ch not in self._connections[user_id]:
                    self._connections[user_id][ch] = set()
                self._connections[user_id][ch].add(websocket)

        # Phase 5+ fix (per deep review): start the Redis PubSub
        # subscriber on the FIRST connection, not on the first
        # broadcast. Without this, a worker that only receives
        # WebSocket clients (and never publishes) would never
        # subscribe to Redis and miss cross-worker broadcasts. The
        # previous code started the subscriber lazily inside
        # broadcast(), which is wrong for read-only workers.
        if (self._subscriber_task is None
                or self._subscriber_task.done()):
            await self._start_subscriber()

        logger.info("ws_connected", user_id=user_id, channels=channels)

    async def disconnect(
        self,
        websocket: WebSocket,
        user_id: str,
    ) -> None:
        """Remove a WebSocket connection."""
        async with self._lock:
            if user_id in self._connections:
                for ch_dict in self._connections[user_id].values():
                    ch_dict.discard(websocket)
                # Cleanup empty entries
                self._connections[user_id] = {
                    ch: socks for ch, socks in self._connections[user_id].items()
                    if socks
                }
                if not self._connections[user_id]:
                    del self._connections[user_id]

        logger.info("ws_disconnected", user_id=user_id)

    async def broadcast(
        self,
        channel: str,
        message: dict[str, Any],
        *,
        user_id: Optional[str] = None,
    ) -> int:
        """Broadcast a message to all connections on a channel.

        If user_id is specified, only send to that user's connections.

        When Redis is available, publishes to Redis PubSub for cross-worker
        delivery AND delivers locally (optimization: skip the roundtrip).
        When Redis is unavailable, delivers locally only (single-instance mode).

        Returns the number of connections the message was sent to (local only;
        cross-worker delivery count is not tracked).
        """
        payload = {
            "channel": channel,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": message,
            "_source_node": self._node_id,
        }

        sent = 0
        dead: list[tuple[str, WebSocket]] = []

        async with self._lock:
            for uid, channels in self._connections.items():
                if user_id and uid != user_id:
                    continue
                sockets = channels.get(channel, set())
                for ws in list(sockets):
                    try:
                        await ws.send_text(json.dumps(payload, default=str))
                        sent += 1
                    except Exception:
                        dead.append((uid, ws))

        # Cleanup dead connections
        for uid, ws in dead:
            await self.disconnect(ws, uid)

        # Publish to Redis PubSub for cross-worker delivery
        if self._redis_healthy or self._redis is not None:
            try:
                if await self._ensure_redis():
                    # Start subscriber on first broadcast (if not already running)
                    if self._subscriber_task is None or self._subscriber_task.done():
                        await self._start_subscriber()
                    redis_channel = f"{REDIS_WS_PREFIX}{channel}"
                    await self._redis.publish(redis_channel, json.dumps(payload, default=str))
            except Exception as exc:
                logger.warning("ws_redis_publish_failed", channel=channel, error=str(exc))
                # Mark Redis as unhealthy temporarily
                self._redis_healthy = False
                # Schedule reconnect after 30s
                try:
                    loop = asyncio.get_running_loop()
                    loop.call_later(30, lambda: setattr(self, '_redis_healthy', True))
                except RuntimeError:
                    pass

        return sent

    async def broadcast_system(
        self,
        event_type: str,
        message: str,
        severity: str = "info",
        **extra,
    ) -> int:
        """Convenience: broadcast a system notification."""
        return await self.broadcast("system", {
            "type": event_type,
            "message": message,
            "severity": severity,
            **extra,
        })

    async def close(self) -> None:
        """Gracefully shut down the subscriber and Redis connection."""
        if self._subscriber_task:
            self._subscriber_task.cancel()
            try:
                await self._subscriber_task
            except asyncio.CancelledError:
                pass
            self._subscriber_task = None

        if self._redis_pubsub:
            try:
                await self._redis_pubsub.unsubscribe()
            except Exception:
                pass
            self._redis_pubsub = None

        if self._redis:
            try:
                await self._redis.close()
            except Exception:
                pass
            self._redis = None

    async def subscribe(self, websocket: WebSocket, user_id: str, channels: list[str]) -> None:
        """Subscribe a WebSocket to additional channels (for dynamic subscribe)."""
        async with self._lock:
            if user_id not in self._connections:
                self._connections[user_id] = {}
            for ch in channels:
                if ch not in self._connections[user_id]:
                    self._connections[user_id][ch] = set()
                self._connections[user_id][ch].add(websocket)

    async def unsubscribe(self, websocket: WebSocket, user_id: str, channels: list[str]) -> None:
        """Unsubscribe a WebSocket from specific channels."""
        async with self._lock:
            if user_id in self._connections:
                for ch in channels:
                    if ch in self._connections[user_id]:
                        self._connections[user_id][ch].discard(websocket)

    @property
    def active_connections(self) -> int:
        """Total number of active WebSocket connections."""
        return sum(
            len(sockets)
            for channels in self._connections.values()
            for sockets in channels.values()
        )

    @property
    def active_users(self) -> int:
        """Number of unique users with active connections."""
        return len(self._connections)

    @property
    def redis_connected(self) -> bool:
        """Whether Redis PubSub is connected."""
        return self._redis is not None and self._redis_healthy


# Global singleton
_manager: Optional[ConnectionManager] = None


def get_notification_manager() -> ConnectionManager:
    global _manager
    if _manager is None:
        _manager = ConnectionManager()
    return _manager


# ── Event publishers (called from services) ───────────────────────────────

async def publish_order_event(
    event_type: str,
    order_id: str,
    platform: str = "",
    status: str = "",
    amount_cents: int = 0,
    **extra,
) -> None:
    """Publish an order event to the notifications hub."""
    manager = get_notification_manager()
    await manager.broadcast("orders", {
        "type": event_type,
        "order_id": order_id,
        "platform": platform,
        "status": status,
        "amount_cents": amount_cents,
        **extra,
    })


async def publish_approval_event(
    event_type: str,
    approval_id: str,
    decision: str = "",
    requested_by: str = "",
    channel: str = "",
    **extra,
) -> None:
    """Publish an approval event to the notifications hub."""
    manager = get_notification_manager()
    await manager.broadcast("approvals", {
        "type": event_type,
        "approval_id": approval_id,
        "decision": decision,
        "requested_by": requested_by,
        "channel": channel,
        **extra,
    })


async def publish_payment_event(
    event_type: str,
    callback_id: str,
    order_id: str = "",
    amount_cents: int = 0,
    matched: bool = True,
    **extra,
) -> None:
    """Publish a payment event to the notifications hub."""
    manager = get_notification_manager()
    channel = "payments" if matched else "dead_letters"
    await manager.broadcast(channel, {
        "type": event_type,
        "callback_id": callback_id,
        "order_id": order_id,
        "amount_cents": amount_cents,
        "matched": matched,
        **extra,
    })


async def publish_dead_letter_event(
    callback_id: str,
    amount_cents: int = 0,
    reason: str = "",
    **extra,
) -> None:
    """Publish a dead-letter event."""
    manager = get_notification_manager()
    await manager.broadcast("dead_letters", {
        "type": "dead_letter.new",
        "callback_id": callback_id,
        "amount_cents": amount_cents,
        "reason": reason,
        **extra,
    })
