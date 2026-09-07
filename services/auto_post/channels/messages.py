"""Async message transports with explicit uncertainty and no automatic retries."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote
from uuid import UUID

import httpx


@dataclass(frozen=True)
class MessagePayload:
    recipient: str
    text: str
    subject: str = ""
    template_name: str | None = None
    language: str = "en"
    reply_to: str | None = None


@dataclass(frozen=True)
class MessageResult:
    status: str
    provider_message_id: str | None = None
    reason: str = ""


class MessageAdapter:
    """Credentials belong to one connection and never mutate process environment.

    An HTTP timeout or server error may follow an accepted send. Return unknown,
    allowing durable orchestration to reconcile instead of duplicating the send.
    """

    SUPPORTED = frozenset({"email", "line", "messenger", "instagram", "whatsapp", "x"})

    def __init__(self, channel: str, credentials: dict[str, str], client: httpx.AsyncClient) -> None:
        if channel not in self.SUPPORTED:
            raise ValueError("unsupported message channel")
        self.channel = channel
        self._credentials = dict(credentials)
        self._client = client

    async def send(self, payload: MessagePayload, *, idempotency_key: str) -> MessageResult:
        token = self._credentials.get("access_token")
        account = self._credentials.get("account_id")
        sender = self._credentials.get("from_email")
        if not token or (self.channel == "email" and not sender) or (
            self.channel in {"messenger", "instagram", "whatsapp"} and not account
        ):
            return MessageResult("failed", reason="credentials_missing")
        if not payload.recipient or not idempotency_key:
            return MessageResult("failed", reason="recipient_and_idempotency_required")
        headers = {"Authorization": f"Bearer {token}", "Cookie": ""}
        body: dict
        if self.channel == "email":
            url = "https://api.resend.com/emails"
            body = {"from": sender, "to": [payload.recipient], "subject": payload.subject,
                    "text": payload.text}
            if payload.reply_to:
                body["reply_to"] = payload.reply_to
            headers["Idempotency-Key"] = idempotency_key
        elif self.channel == "line":
            try:
                headers["X-Line-Retry-Key"] = str(UUID(idempotency_key))
            except ValueError:
                return MessageResult("failed", reason="line_retry_key_must_be_uuid")
            url = "https://api.line.me/v2/bot/message/push"
            body = {"to": payload.recipient, "messages": [{"type": "text", "text": payload.text}]}
        elif self.channel in {"messenger", "instagram"}:
            host = "graph.instagram.com" if self.channel == "instagram" else "graph.facebook.com"
            url = f"https://{host}/v23.0/{quote(account, safe='')}/messages"
            body = {"recipient": {"id": payload.recipient}, "message": {"text": payload.text}}
            if self.channel == "messenger":
                body["messaging_type"] = "RESPONSE"
        elif self.channel == "whatsapp":
            url = f"https://graph.facebook.com/v23.0/{quote(account, safe='')}/messages"
            body = {"messaging_product": "whatsapp", "to": payload.recipient}
            if payload.template_name:
                body.update(type="template", template={"name": payload.template_name,
                                                       "language": {"code": payload.language}})
            else:
                body.update(type="text", text={"body": payload.text})
        else:
            url = f"https://api.x.com/2/dm_conversations/with/{quote(payload.recipient, safe='')}/messages"
            body = {"text": payload.text}
        try:
            response = await self._client.post(url, json=body, headers=headers, timeout=30, auth=None, follow_redirects=False)
        except httpx.HTTPError:
            return MessageResult("unknown", reason="transport_uncertain")
        if response.status_code == 429:
            return MessageResult("deferred", reason="provider_rate_limit")
        if response.status_code >= 500:
            return MessageResult("unknown", reason="provider_uncertain")
        if not 200 <= response.status_code < 300:
            return MessageResult("failed", reason=f"provider_http_{response.status_code}")
        try:
            data = response.json()
            if not isinstance(data, dict):
                return MessageResult("unknown", reason="provider_response_invalid")
            if self.channel == "email":
                provider_id = data.get("id")
            elif self.channel == "line":
                provider_id = data["sentMessages"][0]["id"]
            elif self.channel == "whatsapp":
                provider_id = data["messages"][0]["id"]
            elif self.channel == "x":
                provider_id = data["data"]["dm_event_id"]
            else:
                provider_id = data.get("message_id")
        except (ValueError, KeyError, TypeError, IndexError):
            return MessageResult("unknown", reason="provider_response_invalid")
        if not isinstance(provider_id, str) or not provider_id:
            return MessageResult("unknown", reason="provider_id_missing")
        return MessageResult("sent", provider_message_id=provider_id)
