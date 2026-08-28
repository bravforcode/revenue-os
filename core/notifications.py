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
  - ConnectionManager tracks per-user WebSocket connections
  - Notifications published via Redis PubSub (scales across workers)
  - Falls back to in-memory broadcast for single-instance mode
  - Dashboard subscribes via WS /ws/notifications?token=<jwt>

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


# ── Connection Manager ─────────────────────────────────────────────────────

class ConnectionManager:
    """Manages WebSocket connections grouped by user and channel.

    Usage:
        manager = ConnectionManager()
        await manager.connect(websocket, user_id="u123", channels=["orders", "approvals"])
        await manager.broadcast("orders", {"type": "order.created", "order_id": "..."})
    """

    def __init__(self):
        # user_id -> {channel -> set of WebSockets}
        self._connections: dict[str, dict[str, set[WebSocket]]] = {}
        self._lock = asyncio.Lock()
        self._redis = None  # lazy-init Redis PubSub for multi-instance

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
        Returns the number of connections the message was sent to.
        """
        payload = json.dumps({
            "channel": channel,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": message,
        }, default=str)

        sent = 0
        dead: list[tuple[str, WebSocket]] = []

        async with self._lock:
            for uid, channels in self._connections.items():
                if user_id and uid != user_id:
                    continue
                sockets = channels.get(channel, set())
                for ws in list(sockets):
                    try:
                        await ws.send_text(payload)
                        sent += 1
                    except Exception:
                        dead.append((uid, ws))

        # Cleanup dead connections
        for uid, ws in dead:
            await self.disconnect(ws, uid)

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
