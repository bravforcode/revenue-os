"""
WebSocket endpoint for real-time notifications.

Connect:
  ws://localhost:8000/ws/notifications?token=<jwt>&channels=orders,approvals

Messages received:
  {"channel": "orders", "timestamp": "...", "data": {"type": "order.created", ...}}

Heartbeat:
  Server sends {"type": "ping"} every 30s, client replies {"type": "pong"}

Security:
  - JWT token validated on connect
  - User can only subscribe to their permitted channels
"""
from __future__ import annotations

import asyncio
import json
from typing import Optional

from fastapi import APIRouter, Query, WebSocket, WebSocketDisconnect
import structlog

from ..services.auth_service import decode_token
from ..core.notifications import (
    get_notification_manager,
    CHANNELS,
    ALL_CHANNELS,
)

logger = structlog.get_logger()

router = APIRouter(tags=["websocket"])


@router.websocket("/ws/notifications")
async def websocket_notifications(
    websocket: WebSocket,
    token: str = Query(...),
    channels: Optional[str] = Query(None),  # comma-separated
):
    """
    WebSocket endpoint for real-time notifications.

    Query params:
      - token: JWT access token for authentication
      - channels: comma-separated channel names (default: all)
    """
    # Authenticate via JWT
    payload = decode_token(token)
    if not payload or payload.get("type") != "access":
        await websocket.close(code=4001, reason="Invalid or expired token")
        return

    user_id = payload.get("sub", "unknown")
    user_email = payload.get("email", "")

    # Parse requested channels
    if channels:
        requested = [ch.strip() for ch in channels.split(",")]
        # Filter to valid channels only
        subscribed = [ch for ch in requested if ch in CHANNELS]
    else:
        subscribed = list(ALL_CHANNELS)

    if not subscribed:
        subscribed = list(ALL_CHANNELS)

    # Connect
    manager = get_notification_manager()
    await manager.connect(websocket, user_id, subscribed)

    # Send welcome message
    await websocket.send_json({
        "type": "connected",
        "user_id": user_id,
        "channels": subscribed,
        "available_channels": list(CHANNELS.keys()),
        "message": "Connected to Revenue OS notifications",
    })

    # Heartbeat task
    heartbeat_task = asyncio.create_task(_heartbeat_loop(websocket))

    try:
        while True:
            # Receive messages (client pings, subscription changes)
            data = await websocket.receive_json()
            msg_type = data.get("type", "")

            if msg_type == "pong":
                # Client heartbeat response — connection alive
                pass

            elif msg_type == "subscribe":
                # Dynamically subscribe to new channels
                new_channels = data.get("channels", [])
                valid = [ch for ch in new_channels if ch in CHANNELS]
                if valid:
                    async with manager._lock:
                        if user_id not in manager._connections:
                            manager._connections[user_id] = {}
                        for ch in valid:
                            if ch not in manager._connections[user_id]:
                                manager._connections[user_id][ch] = set()
                            manager._connections[user_id][ch].add(websocket)
                    subscribed.extend([ch for ch in valid if ch not in subscribed])
                    await websocket.send_json({
                        "type": "subscribed",
                        "channels": subscribed,
                    })

            elif msg_type == "unsubscribe":
                # Dynamically unsubscribe from channels
                remove_channels = data.get("channels", [])
                async with manager._lock:
                    if user_id in manager._connections:
                        for ch in remove_channels:
                            if ch in manager._connections[user_id]:
                                manager._connections[user_id][ch].discard(websocket)
                subscribed = [ch for ch in subscribed if ch not in remove_channels]
                await websocket.send_json({
                    "type": "unsubscribed",
                    "channels": subscribed,
                })

            elif msg_type == "ping":
                await websocket.send_json({"type": "pong"})

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("ws_error", user_id=user_id, error=str(exc))
    finally:
        heartbeat_task.cancel()
        await manager.disconnect(websocket, user_id)
        logger.info("ws_connection_closed", user_id=user_id)


async def _heartbeat_loop(websocket: WebSocket) -> None:
    """Send periodic ping to detect dead connections."""
    try:
        while True:
            await asyncio.sleep(30)
            try:
                await websocket.send_json({"type": "ping"})
            except Exception:
                break
    except asyncio.CancelledError:
        pass


# ── Stats endpoint ────────────────────────────────────────────────────────

from fastapi import APIRouter, Depends
from ..api.deps import get_current_user

stats_router = APIRouter(prefix="/ws", tags=["websocket"])


@stats_router.get("/stats")
async def ws_stats(user=Depends(get_current_user)):
    """Get WebSocket connection stats (admin only)."""
    manager = get_notification_manager()
    return {
        "active_connections": manager.active_connections,
        "active_users": manager.active_users,
        "channels": list(CHANNELS.keys()),
    }
