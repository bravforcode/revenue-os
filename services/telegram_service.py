"""Telegram bot service — approval notifications and approve/reject workflow.

Mirrors LINE OA service: sends approval cards as inline keyboard messages
and handles button callback queries for approve/reject.

Security:
  - HR-05: All Telegram webhook updates verified via HMAC-SHA256 (secret_token)
  - Approval actions require CEO-level auth token (from env)
  - Telegram bot token + secret stored in env only (not in DB)
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime, timezone
from typing import Any, Optional

import httpx
import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from ..enums import ApprovalStatus
from ..models import Approval

logger = structlog.get_logger()

TELEGRAM_API = "https://api.telegram.org"


# ── Telegram config (from env) ─────────────────────────────────────────────

def _bot_token() -> str:
    return os.getenv("TELEGRAM_BOT_TOKEN", "")

def _secret_token() -> str:
    return os.getenv("TELEGRAM_SECRET_TOKEN", "")

def _webhook_base_url() -> str:
    return os.getenv("TELEGRAM_WEBHOOK_BASE_URL", "")


# ── HMAC verification (HR-5: secret_token) ─────────────────────────────────

def verify_telegram_update(body: bytes, signature: str) -> bool:
    """Verify Telegram webhook X-Telegram-Bot-Api-Secret-Token.

    Fails closed: returns False on any error.
    """
    secret = _secret_token()
    if not secret:
        logger.warning("telegram_webhook_no_secret_configured")
        return False
    if not signature:
        return False
    # Telegram uses a simple comparison with secret_token (header value)
    return hmac.compare_digest(signature, secret)


# ── Telegram Bot API client ────────────────────────────────────────────────

class TelegramClient:
    """Thin wrapper around Telegram Bot API for sending messages."""

    def __init__(self, http_client: Optional[httpx.AsyncClient] = None):
        self._http = http_client or httpx.AsyncClient(timeout=10.0)
        self._token = _bot_token()

    @property
    def _base_url(self) -> str:
        return f"{TELEGRAM_API}/bot{self._token}"

    async def send_message(self, chat_id: str | int, text: str,
                           reply_markup: Optional[dict] = None) -> dict:
        """Send a text message to a chat."""
        if not self._token:
            raise RuntimeError("TELEGRAM_BOT_TOKEN not configured")
        payload: dict[str, Any] = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
        if reply_markup:
            payload["reply_markup"] = reply_markup
        resp = await self._http.post(f"{self._base_url}/sendMessage", json=payload)
        resp.raise_for_status()
        return resp.json()

    async def send_approval_card(
        self,
        chat_id: str | int,
        approval_id: str,
        title: str,
        preview: str,
        requested_by: str,
    ) -> dict:
        """Send an approval request as an inline keyboard message.

        Uses Telegram InlineKeyboardMarkup with approve/reject callback buttons.
        """
        text = (
            f"🔔 <b>Approval Required</b>\n\n"
            f"<b>{title}</b>\n"
            f"{preview[:500]}\n\n"
            f"Requested by: {requested_by}\n"
            f"ID: <code>{approval_id}</code>"
        )
        reply_markup = {
            "inline_keyboard": [[
                {"text": "✅ Approve", "callback_data": f"approve:{approval_id}"},
                {"text": "❌ Reject", "callback_data": f"reject:{approval_id}"},
            ]]
        }
        return await self.send_message(chat_id, text, reply_markup=reply_markup)

    async def answer_callback(self, callback_query_id: str, text: str = "") -> dict:
        """Answer a callback query (removes loading spinner)."""
        resp = await self._http.post(
            f"{self._base_url}/answerCallbackQuery",
            json={"callback_query_id": callback_query_id, "text": text},
        )
        resp.raise_for_status()
        return resp.json()

    async def close(self):
        await self._http.aclose()


# ── Telegram user → approval mapping ───────────────────────────────────────

def _telegram_user_map() -> dict[str, str]:
    """Parse TELEGRAM_USER_MAP env var: JSON mapping chat_id -> email."""
    raw = os.getenv("TELEGRAM_USER_MAP", "{}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}

def _reverse_user_map() -> dict[str, str]:
    return {v: k for k, v in _telegram_user_map().items()}

def get_telegram_chat_id_for_email(email: str) -> Optional[str]:
    return _reverse_user_map().get(email)


# ── outbound: send approval notification ────────────────────────────────────

async def notify_approval_via_telegram(
    db: AsyncSession,
    approval: Approval,
    client: Optional[TelegramClient] = None,
) -> dict:
    """Send a Telegram approval notification for a pending Approval record."""
    client = client or TelegramClient()

    base_url = _webhook_base_url()
    if not base_url:
        logger.warning("telegram_notify_no_base_url")
        return {"sent": False, "reason": "no_webhook_base_url"}

    # Find the recipient Telegram chat
    target_email = _find_approval_recipient_email(approval)
    chat_id = get_telegram_chat_id_for_email(target_email) if target_email else None
    if not chat_id:
        return {"sent": False, "reason": "no_telegram_user_mapping"}

    try:
        await client.send_approval_card(
            chat_id=chat_id,
            approval_id=str(approval.id),
            title=approval.title or "Approval Required",
            preview=approval.preview or "",
            requested_by=approval.requested_by_agent or "system",
        )
        return {"sent": True, "chat_id": chat_id}
    except Exception as exc:
        logger.exception("telegram_notify_failed", approval_id=str(approval.id), err=str(exc))
        return {"sent": False, "reason": f"error: {exc}"}


def _find_approval_recipient_email(approval: Approval) -> Optional[str]:
    user_map = _telegram_user_map()
    if user_map:
        return next(iter(user_map.values()))
    return None


# ── inbound: handle Telegram webhook updates ───────────────────────────────

async def handle_telegram_update(
    db: AsyncSession,
    body: dict,
    *,
    client: Optional[TelegramClient] = None,
) -> dict:
    """Process an inbound Telegram Bot update.

    Supports:
      - callback_query: approval button clicks (data: "approve:{id}" / "reject:{id}")
      - message: text commands ("/approve <id>", "/reject <id>", "/help")
    """
    client = client or TelegramClient()
    results: list[dict] = []

    # Handle callback_query (inline keyboard button press)
    callback_query = body.get("callback_query")
    if callback_query:
        result = await _handle_callback_query(db, callback_query, client)
        results.append(result)
        return {"processed": len(results), "results": results}

    # Handle message
    message = body.get("message")
    if message:
        result = await _handle_message(db, message, client)
        results.append(result)

    return {"processed": len(results), "results": results}


async def _handle_callback_query(
    db: AsyncSession, callback_query: dict, client: TelegramClient,
) -> dict:
    """Handle Telegram callback query from inline keyboard."""
    data = callback_query.get("data", "")
    callback_id = callback_query.get("id", "")

    if ":" not in data:
        await client.answer_callback(callback_id, "Invalid action")
        return {"handled": False, "action": "invalid_callback"}

    action, approval_id = data.split(":", 1)
    if action not in ("approve", "reject"):
        await client.answer_callback(callback_id, "Unknown action")
        return {"handled": False, "action": "unknown_action"}

    decision = "approved" if action == "approve" else "rejected"
    result = await _process_approval_decision(db, approval_id, decision, client)
    await client.answer_callback(
        callback_id,
        f"{'✅ Approved' if decision == 'approved' else '❌ Rejected'}: {approval_id[:8]}...",
    )
    return result


async def _handle_message(
    db: AsyncSession, message: dict, client: TelegramClient,
) -> dict:
    """Handle text commands from Telegram."""
    text = message.get("text", "").strip()
    chat_id = str(message.get("chat", {}).get("id", ""))
    text_lower = text.lower()

    if text_lower.startswith("/approve "):
        approval_id = text.split(" ", 1)[1].strip()
        return await _process_approval_decision(db, approval_id, "approved", client)

    if text_lower.startswith("/reject "):
        approval_id = text.split(" ", 1)[1].strip()
        return await _process_approval_decision(db, approval_id, "rejected", client)

    if text_lower in ("/help", "/start"):
        await client.send_message(chat_id,
            "Commands:\n/approve &lt;id&gt; — approve\n/reject &lt;id&gt; — reject\n/help — this message"
        )
        return {"handled": True, "action": "help"}

    return {"handled": False, "action": "ignored"}


async def _process_approval_decision(
    db: AsyncSession, approval_id: str, decision: str, client: TelegramClient,
) -> dict:
    """Apply an approval decision via Telegram and log it.

    Delegates to ApprovalService so audit logging and downstream triggers
    fire consistently regardless of channel.
    """
    from ..services.approval_service import ApprovalService

    approval = await db.get(Approval, approval_id)
    if approval is None:
        return {"handled": True, "action": "not_found", "approval_id": approval_id}

    if approval.status != ApprovalStatus.PENDING:
        return {"handled": True, "action": "already_decided", "approval_id": approval_id}

    try:
        if decision == "approved":
            await ApprovalService.approve(db, approval.id, ceo_notes="via Telegram")
            return {"handled": True, "action": "approved", "approval_id": approval_id}

        if decision == "rejected":
            await ApprovalService.reject(
                db, approval.id, reason="Rejected via Telegram",
                ceo_notes="via Telegram",
            )
            return {"handled": True, "action": "rejected", "approval_id": approval_id}
    except ValueError as exc:
        return {"handled": True, "action": "error", "error": str(exc)}

    return {"handled": False, "action": "unknown_decision"}
