"""Authenticated provider replies and delivery outcomes, independent of billing.

Protocols: LINE raw-body HMAC-SHA256; Meta raw-body hex HMAC-SHA256;
Svix message-id.timestamp.body signing for Resend; X Account Activity HMAC.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from datetime import UTC, datetime
from email.utils import parseaddr
from html import unescape
from urllib.parse import quote

from sqlalchemy import func, select, text

from ...models import LeadContact, OutreachMessage, ProviderConnection, WebhookEvent
from .crypto import EnvelopeCipher
from .service import OutreachError, OutreachService, lead_lock, normalize_address


def verify_signature(provider, secret, raw, headers, *, now):
    headers = {key.lower(): value for key, value in headers.items()}
    if not secret:
        raise OutreachError("webhook signature unavailable", 401)
    try:
        if provider == "email":
            timestamp, identifier = headers["svix-timestamp"], headers["svix-id"]
            if abs(now.timestamp() - int(timestamp)) > 300:
                raise ValueError("expired")
            key = base64.b64decode(secret.removeprefix("whsec_"), validate=True)
            signed = f"{identifier}.{timestamp}.".encode() + raw
            expected = base64.b64encode(hmac.new(key, signed, hashlib.sha256).digest()).decode()
            valid = any(hmac.compare_digest(part, "v1," + expected)
                        for part in headers.get("svix-signature", "").split())
        else:
            digest = hmac.new(secret.encode(), raw, hashlib.sha256).digest()
            if provider == "line":
                expected, header = base64.b64encode(digest).decode(), "x-line-signature"
            elif provider in {"messenger", "instagram", "whatsapp"}:
                expected, header = "sha256=" + digest.hex(), "x-hub-signature-256"
            elif provider == "x":
                expected, header = "sha256=" + base64.b64encode(digest).decode(), "x-twitter-webhooks-signature"
            else:
                raise ValueError("unsupported")
            valid = hmac.compare_digest(headers.get(header, ""), expected)
    except (KeyError, ValueError, TypeError):
        valid = False
    if not valid:
        raise OutreachError("invalid webhook signature", 401)


def event_time(value, now):
    unknown = datetime(1970, 1, 1, tzinfo=UTC)
    if value is None:
        return unknown
    try:
        if isinstance(value, str) and value.isdigit():
            value = int(value)
        if isinstance(value, (int, float)):
            parsed = datetime.fromtimestamp(value / 1000 if value > 10**11 else value, UTC)
        else:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.tzinfo and parsed <= now else unknown
    except (ValueError, TypeError, AttributeError, OverflowError):
        return unknown


async def normalize(connection, credentials, event, headers, client, now):
    provider, account = connection.provider, connection.account_id
    if provider == "line":
        if event.get("destination") != account:
            raise OutreachError("webhook account mismatch", 403)
        return [(item.get("webhookEventId") or item.get("message", {}).get("id"),
                 item.get("source", {}).get("userId"), item.get("message", {}).get("text", ""),
                 "reply", event_time(item.get("timestamp"), now))
                for item in event.get("events", []) if item.get("type") == "message"]
    if provider in {"messenger", "instagram", "whatsapp"}:
        result = []
        for entry in event.get("entry", []):
            if provider != "whatsapp" and str(entry.get("id")) != account:
                raise OutreachError("webhook account mismatch", 403)
            for item in entry.get("messaging", []):
                message = item.get("message", {})
                if item.get("recipient", {}).get("id") != account or message.get("is_echo"):
                    continue
                if message.get("mid"):
                    result.append((message["mid"], item.get("sender", {}).get("id"),
                                   message.get("text", ""), "reply", event_time(item.get("timestamp"), now)))
            for change in entry.get("changes", []):
                value = change.get("value", {})
                if str(value.get("metadata", {}).get("phone_number_id")) != account:
                    continue
                for message in value.get("messages", []):
                    if message.get("id"):
                        result.append((message.get("id"), message.get("from"), message.get("text", {}).get("body", ""),
                                       "reply", event_time(message.get("timestamp"), now)))
        return result
    if provider == "x":
        if str(event.get("for_user_id")) != account:
            raise OutreachError("webhook account mismatch", 403)
        return [(item.get("id"), item.get("message_create", {}).get("sender_id"),
                 item.get("message_create", {}).get("message_data", {}).get("text", ""), "reply",
                 event_time(int(item.get("created_timestamp", 0)), now))
                for item in event.get("direct_message_events", [])
                if str(item.get("message_create", {}).get("target", {}).get("recipient_id")) == account]
    if provider == "email":
        data, kind = event.get("data", {}), event.get("type", "")
        identifier = headers.get("svix-id")
        if kind != "email.received":
            return [(identifier, data.get("email_id"), "", kind, event_time(event.get("created_at"), now))]
        alias = (connection.settings.get("reply_alias") or credentials.get("from_email", "")).lower()
        if not alias or alias not in [parseaddr(value)[1].lower() for value in data.get("to", [])]:
            raise OutreachError("inbound email recipient mismatch", 403)
        sender = parseaddr(data.get("from", ""))[1].lower()
        body = data.get("text")
        if body is None:
            if client is None or not data.get("email_id"):
                raise OutreachError("received email retrieval unavailable", 503)
            response = await client.get("https://api.resend.com/emails/receiving/" + quote(data["email_id"], safe=""),
                headers={"Authorization": "Bearer " + credentials.get("access_token", ""), "Cookie": ""},
                timeout=20, follow_redirects=False, auth=None)
            if response.status_code != 200:
                raise OutreachError("received email retrieval failed", 503)
            fetched = response.json()
            if fetched.get("id") != data["email_id"] or parseaddr(fetched.get("from", ""))[1].lower() != sender:
                raise OutreachError("received email identity mismatch", 403)
            body = fetched.get("text")
            if body is None:
                html = fetched.get("html") or ""
                if html.startswith("data:"):
                    html = base64.b64decode(html.split(",", 1)[1]).decode("utf-8", errors="replace")
                body = unescape(re.sub(r"<[^>]*>", " ", html))
        return [(identifier, sender, body, "reply", event_time(event.get("created_at"), now))]
    raise OutreachError("unsupported webhook provider")


async def process_webhook(db, connection_id, raw, headers, *, cipher=None, client=None, now=None):
    now, cipher = now or datetime.now(UTC), cipher or EnvelopeCipher()
    if len(raw) > 2_000_000:
        raise OutreachError("webhook body too large", 413)
    connection = await db.get(ProviderConnection, connection_id)
    if connection is None:
        raise OutreachError("connection not found", 404)
    credentials = json.loads(cipher.decrypt(connection.credentials_ciphertext,
        tenant_id=connection.tenant_id, record_id=str(connection.id), purpose="credentials"))
    headers = {key.lower(): value for key, value in headers.items()}
    verify_signature(connection.provider, credentials.get("webhook_secret"), raw, headers, now=now)
    try:
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise ValueError()
    except (ValueError, UnicodeError):
        raise OutreachError("invalid webhook JSON") from None
    # Serialize account events, including concurrent bounce circuit decisions.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
                     {"scope": "outreach-webhook:" + str(connection.id)})
    if connection.provider == "email":
        key = hashlib.sha256(f"{connection.id}:{headers['svix-id']}".encode()).hexdigest()
        if await db.scalar(select(WebhookEvent.id).where(WebhookEvent.provider == "outreach:email",
                WebhookEvent.event_id == key, WebhookEvent.processed.is_(True))):
            return {"processed": 0, "duplicates": 1}
    service = OutreachService(db, connection.tenant_id, cipher=cipher, actor="verified_webhook")
    items = await normalize(connection, credentials, event, headers, client, now)
    # Acquire the entire batch's lead locks before any event can acquire the
    # global audit lock. A sender must not invert this order on a later lead.
    addresses = {normalize_address(connection.provider, sender)
                 for _, sender, _, kind, _ in items if kind == "reply" and sender}
    lead_ids = list((await db.scalars(select(LeadContact.lead_id).where(
        LeadContact.tenant_id == connection.tenant_id, LeadContact.channel == connection.provider,
        LeadContact.address.in_(addresses)).distinct())).all()) if addresses else []
    for lead_id in sorted(lead_ids, key=str):
        await lead_lock(db, connection.tenant_id, lead_id)
    processed, duplicates = 0, 0
    for identifier, sender, body, kind, received_at in items:
        if not identifier or not sender:
            continue
        key = hashlib.sha256(f"{connection.id}:{identifier}".encode()).hexdigest()
        provider = "outreach:" + connection.provider
        existing = await db.scalar(select(WebhookEvent).where(WebhookEvent.provider == provider, WebhookEvent.event_id == key))
        if existing and existing.processed:
            duplicates += 1
            continue
        if kind == "reply":
            await service.record_inbound(connection.id, sender, str(body)[:100_000],
                                         event_id=str(identifier), now=received_at)
        elif kind in {"email.bounced", "email.failed", "email.delivered", "email.opened"}:
            message = await db.scalar(select(OutreachMessage).where(
                OutreachMessage.tenant_id == connection.tenant_id, OutreachMessage.connection_id == connection.id,
                  OutreachMessage.provider_message_id == sender, OutreachMessage.direction == "out"))
            if message is None:
                # Provider callbacks can beat the sending transaction's result
                # commit. Ask for replay; never acknowledge an unmatched event.
                raise OutreachError("delivery outcome awaits persisted send result", 503)
            if message:
                if kind == "email.bounced":
                    message.status, message.failure_reason = "failed", kind
                elif message.failure_reason != "email.bounced":
                    message.status = {"email.failed": "failed", "email.delivered": "delivered", "email.opened": "read"}[kind]
                await db.flush()
                total = await db.scalar(select(func.count()).select_from(OutreachMessage).where(
                    OutreachMessage.connection_id == connection.id, OutreachMessage.tenant_id == connection.tenant_id,
                    OutreachMessage.direction == "out", OutreachMessage.attempt_count > 0))
                bounced = await db.scalar(select(func.count()).select_from(OutreachMessage).where(
                    OutreachMessage.connection_id == connection.id, OutreachMessage.tenant_id == connection.tenant_id,
                    OutreachMessage.failure_reason == "email.bounced"))
                if total >= max(20, int(connection.settings.get("bounce_minimum", 20))) and bounced / total >= float(connection.settings.get("bounce_threshold", 0.30)):
                    connection.enabled = False
                    await service.audit("connection.bounce_circuit_open", connection)
        if existing is None:
            existing = WebhookEvent(provider=provider, event_id=key, event_type=kind,
                payload={"connection_id": str(connection.id)}, status="processed", processed=True, processed_at=now)
            db.add(existing)
        else:
            existing.processed, existing.processed_at = True, now
        processed += 1
    await db.flush()
    return {"processed": processed, "duplicates": duplicates}
