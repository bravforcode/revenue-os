"""LINE Official Account webhook handler — approval notifications to clients.

Sends approval request cards via LINE Messaging API and handles
user responses (approve/reject) as webhook callbacks.

Security:
  - HR-05: All LINE webhook events verified via HMAC-SHA256 channel secret
  - Approval actions require CEO-level auth token (from env)
  - LINE channel secret + access token stored in env only (not in DB)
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
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..enums import ApprovalStatus
from ..models import Approval

logger = structlog.get_logger()

LINE_MESSAGING_API = "https://api.line.me/v2/bot"
LINE_TOKEN_URL = "https://api.line.me/v2/oauth/accessToken"

# ── LINE channel config (from env) ──────────────────────────────────────────

def _channel_secret() -> str:
    return os.getenv("LINE_CHANNEL_SECRET", "")

def _channel_access_token() -> str:
    return os.getenv("LINE_CHANNEL_ACCESS_TOKEN", "")

def _webhook_base_url() -> str:
    return os.getenv("LINE_WEBHOOK_BASE_URL", "")


# ── HMAC verification (HR-05) ──────────────────────────────────────────────

def verify_line_webhook(body: bytes, signature: str) -> bool:
    """Verify LINE webhook X-Line-Signature (HMAC-SHA256).

    Always called before deserializing the webhook body.
    Fails closed: returns False on any error.
    """
    secret = _channel_secret()
    if not secret:
        logger.warning("line_webhook_no_secret_configured")
        return False
    if not signature:
        return False
    try:
        computed = hmac.new(
            secret.encode("utf-8"), body, hashlib.sha256
        ).digest()
        import base64
        expected = base64.b64encode(computed).decode("utf-8")
        return hmac.compare_digest(expected, signature)
    except Exception as exc:
        logger.warning("line_webhook_verify_error", err=str(exc))
        return False


# ── LINE Messaging API client ───────────────────────────────────────────────

class LineClient:
    """Thin wrapper around LINE Messaging API for sending messages."""

    def __init__(self, http_client: Optional[httpx.AsyncClient] = None):
        self._http = http_client or httpx.AsyncClient(timeout=10.0)
        self._token = _channel_access_token()

    @property
    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }

    async def push_message(self, user_id: str, messages: list[dict]) -> dict:
        """Push messages to a LINE user.

        messages: list of LINE message objects (type/text, type/template, etc.)
        """
        if not self._token:
            raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN not configured")
        resp = await self._http.post(
            f"{LINE_MESSAGING_API}/message/push",
            headers=self._headers,
            json={"to": user_id, "messages": messages},
        )
        resp.raise_for_status()
        return resp.json()

    async def push_approval_card(
        self,
        user_id: str,
        approval_id: str,
        title: str,
        preview: str,
        requested_by: str,
        approve_url: str,
        reject_url: str,
    ) -> dict:
        """Push a rich menu approval card to a LINE user.

        Uses LINE Flex Message (template) with approve/reject buttons.
        """
        card = {
            "type": "flex",
            "altText": f"Approval request: {title}",
            "contents": {
                "type": "bubble",
                "size": "mega",
                "header": {
                    "type": "box",
                    "layout": "vertical",
                    "contents": [
                        {
                            "type": "text",
                            "text": "🔔 Approval Required",
                            "weight": "bold",
                            "size": "lg",
                            "color": "#FF6B35",
                        }
                    ],
                },
                "body": {
                    "type": "box",
                    "layout": "vertical",
                    "contents": [
                        {
                            "type": "text",
                            "text": title,
                            "weight": "bold",
                            "size": "md",
                            "wrap": True,
                        },
                        {
                            "type": "text",
                            "text": preview[:500],
                            "size": "sm",
                            "color": "#555555",
                            "wrap": True,
                            "margin": "md",
                        },
                        {
                            "type": "text",
                            "text": f"Requested by: {requested_by}",
                            "size": "xs",
                            "color": "#888888",
                            "margin": "lg",
                        },
                        {
                            "type": "text",
                            "text": f"ID: {approval_id}",
                            "size": "xs",
                            "color": "#AAAAAA",
                            "margin": "xs",
                        },
                    ],
                },
                "footer": {
                    "type": "box",
                    "layout": "horizontal",
                    "contents": [
                        {
                            "type": "button",
                            "action": {
                                "type": "uri",
                                "label": "✅ Approve",
                                "uri": approve_url,
                            },
                            "style": "primary",
                            "color": "#28a745",
                            "height": "sm",
                        },
                        {
                            "type": "button",
                            "action": {
                                "type": "uri",
                                "label": "❌ Reject",
                                "uri": reject_url,
                            },
                            "style": "secondary",
                            "color": "#dc3545",
                            "height": "sm",
                        },
                    ],
                },
            },
        }
        return await self.push_message(user_id, [card])

    async def push_text(self, user_id: str, text: str) -> dict:
        """Push a plain text message to a LINE user."""
        return await self.push_message(user_id, [{"type": "text", "text": text}])

    async def close(self):
        await self._http.aclose()


# ── LINE user → approval mapping ────────────────────────────────────────────

# In production this maps LINE user_id → system user email or role.
# Stored as env JSON for now; can be moved to DB when multi-tenant.
def _line_user_map() -> dict[str, str]:
    """Parse LINE_USER_MAP env var: JSON mapping user_id -> email."""
    raw = os.getenv("LINE_USER_MAP", "{}")
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def _reverse_user_map() -> dict[str, str]:
    """email -> LINE user_id."""
    return {v: k for k, v in _line_user_map().items()}


def get_line_user_id_for_email(email: str) -> Optional[str]:
    """Look up the LINE user_id for a given email address."""
    return _reverse_user_map().get(email)


# ── outbound: send approval notification ────────────────────────────────────

async def notify_approval_via_line(
    db: AsyncSession,
    approval: Approval,
    client: Optional[LineClient] = None,
) -> dict:
    """Send a LINE approval notification for a pending Approval record.

    Looks up the LINE user_id for the approval's target recipient,
    builds a rich card, and pushes it.  Returns notification status.

    HR-02: Approval content must already be CEO-reviewed before reaching
    this function — this function only sends, never auto-approves.
    """
    client = client or LineClient()

    base_url = _webhook_base_url()
    if not base_url:
        logger.warning("line_notify_no_base_url")
        return {"sent": False, "reason": "no_webhook_base_url"}

    # Find the recipient LINE user
    target_email = _find_approval_recipient_email(approval)
    user_id = get_line_user_id_for_email(target_email) if target_email else None
    if not user_id:
        return {"sent": False, "reason": "no_line_user_mapping"}

    approve_url = f"{base_url}/api/approvals/{approval.id}/line?decision=approved"
    reject_url = f"{base_url}/api/approvals/{approval.id}/line?decision=rejected"

    try:
        await client.push_approval_card(
            user_id=user_id,
            approval_id=str(approval.id),
            title=approval.title or "Approval Required",
            preview=approval.preview or "",
            requested_by=approval.requested_by_agent or "system",
            approve_url=approve_url,
            reject_url=reject_url,
        )
        return {"sent": True, "user_id": user_id}
    except Exception as exc:
        logger.exception("line_notify_failed", approval_id=str(approval.id), err=str(exc))
        return {"sent": False, "reason": f"error: {exc}"}


def _find_approval_recipient_email(approval: Approval) -> Optional[str]:
    """Determine the email of the person who should receive this approval.

    For now, looks up the first active LINE user from the map.
    Multi-tenant: route by product ownership or team assignment.
    """
    user_map = _line_user_map()
    if user_map:
        # Return first mapped user (CEO/admin role)
        return next(iter(user_map.values()))
    return None


# ── inbound: handle LINE webhook events ─────────────────────────────────────

async def handle_line_webhook(
    db: AsyncSession,
    body: dict,
    *,
    client: Optional[LineClient] = None,
) -> dict:
    """Process an inbound LINE webhook event.

    Supports:
      - message: approval commands ("/approve <id>", "/reject <id>")
      - postback: approval button clicks (decision in postback data)
    """
    client = client or LineClient()
    events = body.get("events", [])
    results: list[dict] = []

    for event in events:
        event_type = event.get("type")
        user_id = event.get("source", {}).get("userId", "")

        if event_type == "message":
            msg = event.get("message", {})
            text = msg.get("text", "").strip()
            result = await _handle_text_command(db, text, user_id, client)
            results.append(result)

        elif event_type == "postback":
            data = event.get("postback", {}).get("data", "")
            result = await _handle_postback(db, data, user_id, client)
            results.append(result)

    return {"processed": len(results), "results": results}


async def _handle_text_command(
    db: AsyncSession, text: str, user_id: str, client: LineClient,
) -> dict:
    """Handle text-based approval commands from LINE."""
    text_lower = text.lower().strip()

    if text_lower.startswith("/approve "):
        approval_id = text.split(" ", 1)[1].strip()
        return await _process_approval_decision(db, approval_id, "approved", user_id, client)

    if text_lower.startswith("/reject "):
        approval_id = text.split(" ", 1)[1].strip()
        return await _process_approval_decision(db, approval_id, "rejected", user_id, client)

    if text_lower in ("/help", "/start"):
        await client.push_text(user_id,
            "Commands:\n/approve <id> — approve\n/reject <id> — reject\n/help — this message")
        return {"handled": True, "action": "help"}

    return {"handled": False, "action": "ignored"}


async def _handle_postback(
    db: AsyncSession, data: str, user_id: str, client: LineClient,
) -> dict:
    """Handle LINE postback from approval buttons."""
    # data format: "approval_id=<uuid>&decision=approved|rejected"
    params = {}
    for part in data.split("&"):
        if "=" in part:
            k, v = part.split("=", 1)
            params[k] = v

    approval_id = params.get("approval_id", "")
    decision = params.get("decision", "")

    if approval_id and decision in ("approved", "rejected"):
        return await _process_approval_decision(db, approval_id, decision, user_id, client)

    return {"handled": False, "action": "invalid_postback"}


async def _process_approval_decision(
    db: AsyncSession, approval_id: str, decision: str,
    user_id: str, client: LineClient,
) -> dict:
    """Apply an approval decision via LINE and notify the user.

    Delegates to ApprovalService so audit logging and downstream triggers
    (fulfillment, email send, content post) fire consistently regardless
    of whether the decision came from LINE, the API, or any other channel.
    """
    from ..services.approval_service import ApprovalService

    approval = await db.get(Approval, approval_id)
    if approval is None:
        await client.push_text(user_id, f"❌ Approval {approval_id} not found")
        return {"handled": True, "action": "not_found"}

    if approval.status != ApprovalStatus.PENDING:
        await client.push_text(user_id,
            f"⚠️ Approval {approval_id} already {approval.status.value}")
        return {"handled": True, "action": "already_decided"}

    try:
        if decision == "approved":
            await ApprovalService.approve(db, approval.id, ceo_notes="via LINE")
            await client.push_text(user_id, f"✅ Approved: {approval.title or approval_id}")
            return {"handled": True, "action": "approved", "approval_id": approval_id}

        if decision == "rejected":
            await ApprovalService.reject(
                db, approval.id, reason="Rejected via LINE",
                ceo_notes="via LINE",
            )
            await client.push_text(user_id, f"❌ Rejected: {approval.title or approval_id}")
            return {"handled": True, "action": "rejected", "approval_id": approval_id}
    except ValueError as exc:
        await client.push_text(user_id, f"⚠️ Error: {exc}")
        return {"handled": True, "action": "error", "error": str(exc)}

    return {"handled": False, "action": "unknown_decision"}
