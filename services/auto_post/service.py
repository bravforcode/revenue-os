"""Tenant-scoped outreach records, explicit approvals, and reply safeguards."""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select, text, update

from ...enums import ApprovalStatus, LeadStatus
from ...models import (
    Approval,
    Deal,
    Lead,
    LeadContact,
    OutreachCampaign,
    OutreachMessage,
    OutreachSuppression,
    ProviderConnection,
    PublicationAttempt,
)
from ..audit_helpers import record_audit
from .channels.messages import MessageAdapter, MessagePayload
from .channels.publishers import PublishAdapter, PublishPayload
from .crypto import EnvelopeCipher
from .governance.policy import is_opt_out
from .templates import score_profile

PENDING = ("draft", "review", "pending_approval", "approved", "queued", "scheduled", "processing", "deferred")
SETTINGS = {"hourly_limit", "daily_limit", "reply_alias", "approved_templates", "bounce_threshold", "bounce_minimum"}


class OutreachError(ValueError):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def normalize_address(channel: str, address: str) -> str:
    return address.strip().lower() if channel == "email" else address.strip()


def address_hash(channel: str, address: str) -> str:
    return hashlib.sha256(normalize_address(channel, address).encode()).hexdigest()


async def lead_lock(db, tenant_id, lead_id):
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope,0))"),
                     {"scope": f"outreach-lead:{tenant_id}:{lead_id}"})


class OutreachService:
    def __init__(self, db, tenant_id: str, *, cipher=None, actor: str = "system"):
        if not tenant_id or tenant_id == "__legacy_unassigned__":
            raise OutreachError("tenant membership required", 403)
        self.db, self.tenant_id, self.actor = db, tenant_id, actor
        self.cipher = cipher or EnvelopeCipher()

    async def get(self, model, identifier):
        try:
            identifier = UUID(str(identifier))
        except (ValueError, TypeError):
            raise OutreachError("record not found", 404) from None
        row = await self.db.scalar(select(model).where(model.id == identifier, model.tenant_id == self.tenant_id))
        if row is None:
            raise OutreachError("record not found", 404)
        return row

    async def audit(self, action, row):
        await record_audit(self.db, event_type="outreach." + action, message=action,
            object_type=type(row).__name__, object_id=row.id,
            metadata={"tenant_id": self.tenant_id, "actor": self.actor})
        # Server-side on-update timestamps must be loaded before synchronous DTO serialization.
        await self.db.refresh(row)

    async def list(self, model, *, limit=100, offset=0, **filters):
        query = select(model).where(model.tenant_id == self.tenant_id)
        for key, value in filters.items():
            query = query.where(getattr(model, key) == value)
        return list((await self.db.scalars(query.order_by(model.id).offset(max(0, offset)).limit(min(limit, 500)))).all())

    async def create_lead(self, *, email=None, signals=None, signal_provenance=None, **fields):
        if signals and not (signal_provenance or "").strip():
            raise OutreachError("scoring evidence provenance required")
        allowed = {"name", "company", "title", "website", "country", "timezone", "notes", "source"}
        if set(fields) - allowed:
            raise OutreachError("unsupported lead fields")
        if fields.get("timezone"):
            try:
                ZoneInfo(fields["timezone"])
            except (ZoneInfoNotFoundError, ValueError):
                raise OutreachError("invalid timezone") from None
        row = Lead(tenant_id=self.tenant_id, email=normalize_address("email", email) if email else None,
                   score=float(score_profile(**(signals or {"channels": []}))),
                   metadata_={"scoring": {"signals": signals, "provenance": signal_provenance}} if signals else {}, **fields)
        self.db.add(row)
        await self.db.flush()
        await self.audit("lead.created", row)
        return row

    async def create_contact(self, lead_id, *, channel, address, consent=False, consent_source=None):
        await self.get(Lead, lead_id)
        if channel not in MessageAdapter.SUPPORTED or not address.strip():
            raise OutreachError("channel and address required")
        if consent and not (consent_source and consent_source.strip()):
            raise OutreachError("consent evidence required")
        row = LeadContact(tenant_id=self.tenant_id, lead_id=lead_id, channel=channel,
            address=normalize_address(channel, address), consent=consent, consent_source=consent_source)
        self.db.add(row)
        await self.db.flush()
        await self.audit("contact.created", row)
        return row

    async def verify_contact_eligibility(self, identifier, *, evidence, eligible):
        contact = await self.get(LeadContact, identifier)
        await lead_lock(self.db, self.tenant_id, contact.lead_id)
        await self.db.refresh(contact)
        if contact.channel not in {"x", "line"}:
            raise OutreachError("manual eligibility only supports X and LINE")
        if not evidence.strip():
            raise OutreachError("eligibility verification evidence required")
        lead = await self.get(Lead, contact.lead_id)
        await self.db.refresh(lead)
        if contact.channel == "x":
            contact.recipient_eligible = eligible
        else:
            contact.is_friend = eligible
        verifications = dict((lead.metadata_ or {}).get("contact_eligibility", {}))
        verifications[str(contact.id)] = {"channel": contact.channel, "eligible": eligible,
            "evidence": evidence, "actor": self.actor, "verified_at": datetime.now(UTC).isoformat()}
        lead.metadata_ = dict(lead.metadata_ or {}, contact_eligibility=verifications)
        await self.audit("contact.eligibility_verified", contact)
        return contact

    async def create_campaign(self, *, name, language="en", sender=None, offer=None):
        if language not in {"en", "th", "id"}:
            raise OutreachError("unsupported language")
        row = OutreachCampaign(tenant_id=self.tenant_id, name=name, language=language, sender=sender, offer=offer)
        self.db.add(row)
        await self.db.flush()
        await self.audit("campaign.created", row)
        return row

    async def create_connection(self, *, provider, account_id, credentials, settings=None):
        if provider not in MessageAdapter.SUPPORTED | PublishAdapter.SUPPORTED:
            raise OutreachError("unsupported provider")
        if set(settings or {}) - SETTINGS:
            raise OutreachError("unsupported connection settings")
        identifier = uuid4()
        envelope = self.cipher.encrypt(json.dumps(dict(credentials, account_id=account_id)).encode(),
            tenant_id=self.tenant_id, record_id=str(identifier), purpose="credentials")
        row = ProviderConnection(id=identifier, tenant_id=self.tenant_id, provider=provider,
            account_id=account_id, credentials_ciphertext=envelope, settings=settings or {}, enabled=False)
        self.db.add(row)
        await self.db.flush()
        await self.audit("connection.created", row)
        return row

    async def rotate_connection(self, identifier, *, credentials, settings=None):
        row = await self.get(ProviderConnection, identifier)
        if settings is not None and set(settings) - SETTINGS:
            raise OutreachError("unsupported connection settings")
        row.credentials_ciphertext = self.cipher.encrypt(
            json.dumps(dict(credentials, account_id=row.account_id)).encode(),
            tenant_id=self.tenant_id, record_id=str(row.id), purpose="credentials")
        row.settings = settings if settings is not None else {
            key: value for key, value in row.settings.items() if key != "verification"}
        row.enabled, row.verified_at = False, None
        await self.audit("connection.credentials_rotated", row)
        return row

    async def verify_connection(self, identifier, *, evidence, enabled=False):
        row = await self.get(ProviderConnection, identifier)
        if not evidence.strip():
            raise OutreachError("manual account verification evidence required")
        row.verified_at = datetime.now(UTC)
        row.enabled = enabled
        row.settings = dict(row.settings, verification={"method": "manual", "evidence": evidence,
                                                       "actor": self.actor})
        await self.audit("connection.manually_verified", row)
        return row

    async def create_message(self, *, lead_id, contact_id, connection_id, text: str,
                             subject="", campaign_id=None, template_name=None, language="en",
                             scheduled_at=None, sequence_step=0):
        lead = await self.get(Lead, lead_id)
        contact = await self.get(LeadContact, contact_id)
        connection = await self.get(ProviderConnection, connection_id)
        if contact.lead_id != lead.id or contact.channel != connection.provider:
            raise OutreachError("contact or provider does not match lead")
        if campaign_id:
            await self.get(OutreachCampaign, campaign_id)
        if scheduled_at is not None and scheduled_at.tzinfo is None:
            raise OutreachError("scheduled_at must include timezone")
        identifier = uuid4()
        payload = MessagePayload(contact.address, text, subject, template_name, language,
                                 connection.settings.get("reply_alias"))
        row = OutreachMessage(id=identifier, tenant_id=self.tenant_id, lead_id=lead.id,
            contact_id=contact.id, connection_id=connection.id, campaign_id=campaign_id,
            idempotency_key=str(identifier), status="draft", sequence_step=sequence_step,
            retention_until=datetime.now(UTC) + timedelta(days=90),
            scheduled_at=scheduled_at, metadata_={"manual_review": sequence_step == 3},
            payload_ciphertext=self.cipher.encrypt(json.dumps(asdict(payload)).encode(),
                tenant_id=self.tenant_id, record_id=str(identifier), purpose="message"))
        self.db.add(row)
        await self.db.flush()
        await self.audit("message.drafted", row)
        return row

    async def approve_message(self, identifier):
        row = await self.get(OutreachMessage, identifier)
        await lead_lock(self.db, self.tenant_id, row.lead_id)
        await self.db.refresh(row)
        if row.direction != "out" or row.status not in {"draft", "review", "pending_approval", "queued", "scheduled", "deferred"}:
            raise OutreachError("message cannot be approved in its current state", 409)
        now = datetime.now(UTC)
        approval = await self.db.get(Approval, row.approval_id) if row.approval_id else None
        if approval and (approval.object_id != row.id or approval.object_type != "outreach_message"):
            raise OutreachError("approval object mismatch", 409)
        if approval is None:
            approval = Approval(object_type="outreach_message", object_id=row.id)
            self.db.add(approval)
        approval.status, approval.reviewed_at = ApprovalStatus.APPROVED, now
        approval.expires_at = now + timedelta(hours=24)
        approval.requested_by_agent = "outreach_manual:" + self.actor[:80]
        await self.db.flush()
        row.approval_id = approval.id
        row.status = "scheduled" if row.scheduled_at and row.scheduled_at > now else "queued"
        await self.audit("message.manually_approved", row)
        return row

    async def set_paused(self, identifier, paused=True):
        lead = await self.get(Lead, identifier)
        await lead_lock(self.db, self.tenant_id, lead.id)
        lead.sequence_paused = paused
        await self.audit("lead.paused" if paused else "lead.manually_resumed", lead)
        return lead

    async def record_inbound(self, connection_id, address, body, *, event_id, now=None):
        now = now or datetime.now(UTC)
        connection = await self.get(ProviderConnection, connection_id)
        contact = await self.db.scalar(select(LeadContact).where(
            LeadContact.tenant_id == self.tenant_id, LeadContact.channel == connection.provider,
            LeadContact.address == normalize_address(connection.provider, address)))
        if contact is None:
            return None  # Unknown sender is never turned into a consented contact.
        await lead_lock(self.db, self.tenant_id, contact.lead_id)
        lead = await self.get(Lead, contact.lead_id)
        identifier = uuid4()
        key = "in:" + hashlib.sha256(f"{connection.id}:{event_id}".encode()).hexdigest()
        existing = await self.db.scalar(select(OutreachMessage).where(
            OutreachMessage.tenant_id == self.tenant_id, OutreachMessage.idempotency_key == key))
        if existing:
            return existing
        row = OutreachMessage(id=identifier, tenant_id=self.tenant_id, lead_id=lead.id,
            contact_id=contact.id, connection_id=connection.id, direction="in", status="received",
            idempotency_key=key, provider_message_id=event_id[:255], received_at=now,
            retention_until=now + timedelta(days=90),
            payload_ciphertext=self.cipher.encrypt(json.dumps({"text": body}).encode(),
                tenant_id=self.tenant_id, record_id=str(identifier), purpose="message"))
        self.db.add(row)
        lead.sequence_paused, lead.status = True, LeadStatus.RESPONDED
        lead.last_touch_at = now
        contact.last_inbound_at = max(contact.last_inbound_at or now, now)
        if is_opt_out(body):
            digest = address_hash(contact.channel, contact.address)
            suppression = await self.db.scalar(select(OutreachSuppression).where(
                OutreachSuppression.tenant_id == self.tenant_id,
                OutreachSuppression.channel == contact.channel, OutreachSuppression.address_hash == digest))
            if not suppression:
                self.db.add(OutreachSuppression(tenant_id=self.tenant_id, channel=contact.channel,
                    address_hash=digest, reason="recipient_opt_out"))
        await self.db.execute(update(OutreachMessage).where(
            OutreachMessage.tenant_id == self.tenant_id, OutreachMessage.lead_id == lead.id,
            OutreachMessage.direction == "out", OutreachMessage.status.in_(PENDING),
        ).values(status="cancelled", failure_reason="recipient_reply"))
        await self.db.flush()
        await self.audit("reply.received", row)
        return row

    async def create_deal(self, lead_id, *, title, amount_cents=None, currency="THB", checkout_url=None):
        await self.get(Lead, lead_id)
        if amount_cents is not None and amount_cents < 0:
            raise OutreachError("amount must be nonnegative")
        if checkout_url:
            url = urlsplit(checkout_url)
            if url.scheme != "https" or not url.hostname or url.username or url.password:
                raise OutreachError("merchant checkout must be an external HTTPS URL")
        row = Deal(tenant_id=self.tenant_id, lead_id=lead_id, title=title, amount_cents=amount_cents,
                   currency=currency.upper(), checkout_url=checkout_url)
        self.db.add(row)
        await self.db.flush()
        await self.audit("deal.created", row)
        return row

    async def stats(self):
        result = {}
        for name, model in (("leads", Lead), ("messages", OutreachMessage), ("deals", Deal)):
            result[name] = await self.db.scalar(select(func.count()).select_from(model).where(model.tenant_id == self.tenant_id))
        return result

    async def set_deal_status(self, identifier, status, *, lost_reason=None):
        if status not in {"open", "won", "lost"}:
            raise OutreachError("invalid deal status")
        row = await self.get(Deal, identifier)
        await lead_lock(self.db, self.tenant_id, row.lead_id)
        row.status, row.lost_reason = status, lost_reason
        row.closed_at = datetime.now(UTC) if status != "open" else None
        if status != "open":
            lead = await self.get(Lead, row.lead_id)
            lead.status = LeadStatus.CONVERTED if status == "won" else LeadStatus.LOST
            lead.sequence_paused, lead.next_step_at = True, None
            await self.db.execute(update(OutreachMessage).where(
                OutreachMessage.tenant_id == self.tenant_id, OutreachMessage.lead_id == lead.id,
                OutreachMessage.direction == "out", OutreachMessage.status.in_(PENDING),
            ).values(status="cancelled", failure_reason="deal_closed"))
        await self.audit("deal.updated", row)
        return row

    async def create_publication(self, *, connection_id, scheduled_at=None, **payload_fields):
        connection = await self.get(ProviderConnection, connection_id)
        if connection.provider not in PublishAdapter.SUPPORTED:
            raise OutreachError("connection does not support publishing")
        if scheduled_at is not None and scheduled_at.tzinfo is None:
            raise OutreachError("scheduled_at must include timezone")
        import base64
        import binascii

        media_base64 = payload_fields.pop("media_base64", None)
        if media_base64 is not None:
            try:
                decoded = base64.b64decode(media_base64, validate=True)
            except (ValueError, binascii.Error):
                raise OutreachError("invalid media base64") from None
            if not decoded or len(decoded) > 20 * 1024 * 1024:
                raise OutreachError("media base64 must decode to 1 byte through 20 MiB")
        if connection.provider == "youtube" and not media_base64:
            raise OutreachError("YouTube requires bounded media_base64 video upload")
        payload = PublishPayload(**payload_fields)
        encoded_payload = dict(asdict(payload), media_base64=media_base64)
        identifier = uuid4()
        row = PublicationAttempt(id=identifier, tenant_id=self.tenant_id, connection_id=connection.id,
            idempotency_key=str(identifier), status="draft", scheduled_at=scheduled_at,
            payload_ciphertext=self.cipher.encrypt(json.dumps(encoded_payload).encode(),
                tenant_id=self.tenant_id, record_id=str(identifier), purpose="publication"))
        self.db.add(row)
        await self.db.flush()
        await self.audit("publication.drafted", row)
        return row

    async def approve_publication(self, identifier):
        row = await self.get(PublicationAttempt, identifier)
        # Serialize approvals with worker claims, then discard any stale identity-map status.
        await self.db.refresh(row, with_for_update=True)
        if row.status not in {"draft", "review", "approved", "scheduled", "deferred", "pending"}:
            raise OutreachError("publication cannot be approved in its current state", 409)
        approval = await self.db.scalar(select(Approval).where(
            Approval.object_id == row.id, Approval.object_type == "outreach_publication"))
        if approval is None:
            approval = Approval(object_type="outreach_publication", object_id=row.id)
            self.db.add(approval)
        now = datetime.now(UTC)
        approval.status, approval.reviewed_at = ApprovalStatus.APPROVED, now
        approval.expires_at = now + timedelta(hours=24)
        approval.requested_by_agent = "outreach_manual:" + self.actor[:80]
        row.status = "scheduled" if row.scheduled_at and row.scheduled_at > now else "approved"
        await self.db.flush()
        await self.audit("publication.manually_approved", row)
        return row
