"""Durable claims and dispatch; uncertain attempts require reconciliation."""
from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select, update

from ...enums import ApprovalStatus, LeadStatus
from ...models import (
    Approval,
    Lead,
    LeadContact,
    OutreachCampaign,
    OutreachMessage,
    OutreachSuppression,
    ProviderConnection,
    PublicationAttempt,
)
from ..kill_switch import MoneyKillSwitch
from .billing import has_entitlement
from .capabilities import channel_enabled, flag
from .channels.messages import MessagePayload, MessageResult
from .channels.publishers import PublishPayload, PublishResult
from .governance.policy import SendContext, evaluate_send
from .rate_limiter import RateLimitUnavailable
from .service import PENDING, OutreachService, address_hash, lead_lock
from .templates import SEQUENCE_DAYS, render_template


async def facts(service, row, *, now, entitlement, killed):
    lead = await service.get(Lead, row.lead_id)
    contact = await service.get(LeadContact, row.contact_id)
    connection = await service.get(ProviderConnection, row.connection_id)
    # Refresh after locking: another transaction may have paused or revoked access.
    for item in (lead, contact, connection):
        await service.db.refresh(item)
    approval = await service.db.get(Approval, row.approval_id) if row.approval_id else None
    if approval:
        await service.db.refresh(approval)
    approved = bool(approval and approval.status == ApprovalStatus.APPROVED
        and approval.object_type == "outreach_message" and approval.object_id == row.id
        and approval.requested_by_agent and approval.requested_by_agent.startswith("outreach_manual:")
        and approval.expires_at and approval.expires_at > now)
    suppressed = await service.db.scalar(select(OutreachSuppression.id).where(
        OutreachSuppression.tenant_id == service.tenant_id, OutreachSuppression.channel == contact.channel,
        OutreachSuppression.address_hash == address_hash(contact.channel, contact.address)))
    payload = MessagePayload(**json.loads(service.cipher.decrypt(row.payload_ciphertext,
        tenant_id=service.tenant_id, record_id=str(row.id), purpose="message")))
    if payload.recipient != contact.address or contact.lead_id != lead.id or connection.provider != contact.channel:
        return None, lead, contact, connection, payload
    try:
        killed_now = killed() or flag("OUTREACH_KILL_SWITCH")
    except Exception:
        killed_now = True
    credentials = json.loads(service.cipher.decrypt(connection.credentials_ciphertext,
        tenant_id=service.tenant_id, record_id=str(connection.id), purpose="credentials"))
    reply_ready = bool(credentials.get("webhook_secret"))
    if contact.channel == "email":
        reply_ready = reply_ready and bool(credentials.get("from_email") and connection.settings.get("reply_alias"))
    context = SendContext(tenant_id=service.tenant_id, channel=contact.channel,
        entitled=await entitlement(service.db, service.tenant_id, now=now),
        enabled=channel_enabled(contact.channel), connected=bool(connection.enabled and connection.verified_at and reply_ready),
        approved=approved, consent=contact.consent, timezone=lead.timezone,
        suppressed=bool(suppressed), kill_switch=killed_now, paused=lead.sequence_paused,
        last_inbound_at=contact.last_inbound_at, is_friend=contact.is_friend,
        approved_template=bool(payload.template_name and payload.template_name in connection.settings.get("approved_templates", [])),
        recipient_eligible=contact.recipient_eligible)
    if row.campaign_id:
        campaign = await service.get(OutreachCampaign, row.campaign_id)
        await service.db.refresh(campaign)
        if not campaign.enabled:
            from dataclasses import replace
            context = replace(context, paused=True)
    return evaluate_send(context, now=now), lead, contact, connection, payload


async def next_draft(service, row, lead, contact, now):
    if contact.channel == "email" and row.sequence_step >= len(SEQUENCE_DAYS) - 1:
        lead.status, lead.sequence_paused, lead.next_step_at = LeadStatus.NURTURE, True, None
        await service.audit("lead.sequence_completed", lead)
        return
    if contact.channel != "email" or not row.campaign_id or lead.sequence_paused:
        return
    campaign = await service.get(OutreachCampaign, row.campaign_id)
    if not campaign.enabled or not campaign.sender or not campaign.offer:
        return
    step = row.sequence_step + 1
    draft = render_template(language=campaign.language, step=step, sender=campaign.sender,
        offer=campaign.offer, name=lead.name or "", company=lead.company or "your team")
    due = (lead.first_touch_at or now) + timedelta(days=SEQUENCE_DAYS[step])
    await service.create_message(lead_id=lead.id, contact_id=contact.id, connection_id=row.connection_id,
        text=draft.body, subject=draft.subject, campaign_id=campaign.id,
        language=campaign.language, sequence_step=step, scheduled_at=due)
    lead.sequence_step, lead.next_step_at = step, due


async def send_due(db, tenant_id, *, cipher, adapter_factory, rate_limiter,
                   entitlement=has_entitlement, killed=None, now=None, clock=None, limit=50):
    fixed_now = now
    clock = clock or (lambda: fixed_now or datetime.now(UTC))
    now = clock()
    killed = killed or MoneyKillSwitch().is_triggered
    service = OutreachService(db, tenant_id, cipher=cipher)
    # A crashed worker may already have sent. Never automatically replay it.
    await db.execute(update(OutreachMessage).where(
        OutreachMessage.tenant_id == tenant_id, OutreachMessage.status.in_(["sending", "processing"]),
        OutreachMessage.claim_expires_at < now,
    ).values(status="unknown", failure_reason="abandoned_claim"))
    await db.commit()
    results = []
    for _ in range(limit):
        now = clock()
        row = await db.scalar(select(OutreachMessage).where(
            OutreachMessage.tenant_id == tenant_id, OutreachMessage.direction == "out",
            OutreachMessage.status.in_(["queued", "scheduled", "deferred"]),
            or_(OutreachMessage.scheduled_at.is_(None), OutreachMessage.scheduled_at <= now),
        ).order_by(OutreachMessage.scheduled_at.asc().nullsfirst(), OutreachMessage.id)
         .with_for_update(skip_locked=True).limit(1))
        if row is None:
            break
        row.status, row.claim_expires_at = "processing", now + timedelta(minutes=5)
        identifier, lead_id = row.id, row.lead_id
        await db.commit()
        await lead_lock(db, tenant_id, lead_id)
        await db.refresh(row)
        if row.status != "processing":
            await db.commit()
            continue
        try:
            decision, lead, contact, connection, payload = await facts(service, row, now=now, entitlement=entitlement, killed=killed)
            if decision is None or not decision.allowed:
                row.status = "deferred"
                row.failure_reason = decision.reason if decision else "contact_mismatch"
                row.scheduled_at = (decision.retry_at if decision else None) or now + timedelta(minutes=15)
                await db.commit()
                results.append({"id": str(identifier), "status": "deferred"})
                continue
            allowed = await rate_limiter.acquire(tenant_id, contact.channel,
                hourly=int(connection.settings.get("hourly_limit", 50)), daily=int(connection.settings.get("daily_limit", 200)))
            if not allowed:
                raise RateLimitUnavailable("rate_limit")
            credentials = json.loads(service.cipher.decrypt(connection.credentials_ciphertext,
                tenant_id=tenant_id, record_id=str(connection.id), purpose="credentials"))
            credentials["account_id"] = connection.account_id
        except Exception:
            row.status, row.failure_reason = "deferred", "dispatch_facts_unavailable"
            row.scheduled_at = now + timedelta(minutes=15)
            await db.commit()
            continue
        row.status, row.attempt_count = "sending", row.attempt_count + 1
        row.retention_until = now + timedelta(days=90)
        await service.audit("message.sending_intent", row)
        await db.commit()  # Durable intent exists before the external effect.
        # The transaction lock is deliberately held during the bounded send:
        # reply/pause processing uses the same lock, serializing the final check.
        await lead_lock(db, tenant_id, lead_id)
        await db.refresh(row)
        try:
            now = clock()
            decision, lead, contact, connection, payload = await facts(service, row, now=now, entitlement=entitlement, killed=killed)
            if row.status != "sending" or decision is None or not decision.allowed:
                row.status, row.failure_reason = "cancelled", "dispatch_recheck_blocked"
                await db.commit()
                continue
            credentials = json.loads(service.cipher.decrypt(connection.credentials_ciphertext,
                tenant_id=tenant_id, record_id=str(connection.id), purpose="credentials"))
            credentials["account_id"] = connection.account_id
            adapter = adapter_factory(contact.channel, credentials)
            result = await asyncio.wait_for(adapter.send(payload, idempotency_key=row.idempotency_key), timeout=35)
        except Exception:
            result = MessageResult("unknown", reason="transport_uncertain")
        row.status = result.status if result.status in {"sent", "failed", "unknown", "deferred"} else "unknown"
        now = clock()
        if row.status == "sent" and not result.provider_message_id:
            row.status = "unknown"
        row.provider_message_id, row.failure_reason = result.provider_message_id, result.reason[:1000]
        row.claim_expires_at = None
        if row.status == "deferred":
            row.scheduled_at = now + timedelta(minutes=15)
        if row.status == "sent":
            row.sent_at, lead.last_touch_at = now, now
            lead.first_touch_at = lead.first_touch_at or now
            await next_draft(service, row, lead, contact, now)
        await service.audit("message." + row.status, row)
        await db.commit()
        results.append({"id": str(identifier), "status": row.status})
    return results


async def purge_retention(db, *, now=None):
    result = await db.execute(update(OutreachMessage).where(
        OutreachMessage.retention_until < (now or datetime.now(UTC)),
        OutreachMessage.status.notin_(PENDING), OutreachMessage.payload_ciphertext.is_not(None),
    ).values(payload_ciphertext=None))
    return result.rowcount


async def publish_due(db, tenant_id, *, cipher, adapter_factory, rate_limiter,
                      entitlement=has_entitlement, killed=None, now=None, clock=None, limit=25):
    fixed_now = now
    clock = clock or (lambda: fixed_now or datetime.now(UTC))
    killed = killed or MoneyKillSwitch().is_triggered
    service = OutreachService(db, tenant_id, cipher=cipher)
    now = clock()
    await db.execute(update(PublicationAttempt).where(
        PublicationAttempt.tenant_id == tenant_id, PublicationAttempt.status == "processing",
        or_(PublicationAttempt.checkpoint["_claim_expires_at"].astext.is_(None),
            PublicationAttempt.checkpoint["_claim_expires_at"].astext < now.isoformat()),
    ).values(status="unknown"))
    await db.commit()
    results = []
    for _ in range(limit):
        now = clock()
        row = await db.scalar(select(PublicationAttempt).where(
            PublicationAttempt.tenant_id == tenant_id,
            PublicationAttempt.status.in_(["approved", "scheduled", "pending", "deferred"]),
            or_(PublicationAttempt.scheduled_at.is_(None), PublicationAttempt.scheduled_at <= now),
        ).order_by(PublicationAttempt.id).with_for_update(skip_locked=True).limit(1))
        if row is None:
            break
        row.status = "processing"
        row.checkpoint = dict(row.checkpoint, _claim_expires_at=(now + timedelta(minutes=5)).isoformat())
        await db.commit()
        try:
            connection = await service.get(ProviderConnection, row.connection_id)
            approval = await db.scalar(select(Approval).where(Approval.object_type == "outreach_publication",
                Approval.object_id == row.id, Approval.status == ApprovalStatus.APPROVED,
                Approval.requested_by_agent.startswith("outreach_manual:"), Approval.expires_at > clock()))
            if not (approval and connection.enabled and connection.verified_at
                    and channel_enabled(connection.provider) and not killed()
                    and not flag("OUTREACH_KILL_SWITCH") and await entitlement(db, tenant_id, now=clock())):
                row.status, row.scheduled_at = "deferred", clock() + timedelta(minutes=15)
                await db.commit()
                continue
            if not await rate_limiter.acquire(tenant_id, connection.provider,
                    hourly=int(connection.settings.get("hourly_limit", 50)), daily=int(connection.settings.get("daily_limit", 200))):
                raise RateLimitUnavailable("rate_limit")
            credentials = json.loads(cipher.decrypt(connection.credentials_ciphertext,
                tenant_id=tenant_id, record_id=str(connection.id), purpose="credentials"))
            credentials["account_id"] = connection.account_id
            payload_fields = json.loads(cipher.decrypt(row.payload_ciphertext,
                tenant_id=tenant_id, record_id=str(row.id), purpose="publication"))
            media_base64 = payload_fields.pop("media_base64", None)
            if media_base64:
                import base64
                payload_fields["media_bytes"] = base64.b64decode(media_base64, validate=True)
            payload = PublishPayload(**payload_fields)
            await db.refresh(connection)
            await db.refresh(approval)
            if not (connection.enabled and connection.verified_at and approval.expires_at > clock()
                    and approval.status == ApprovalStatus.APPROVED and channel_enabled(connection.provider)
                    and not killed() and not flag("OUTREACH_KILL_SWITCH")
                    and await entitlement(db, tenant_id, now=clock())):
                raise RateLimitUnavailable("publication_recheck_blocked")
        except Exception:
            row.status, row.scheduled_at = "deferred", clock() + timedelta(minutes=15)
            await db.commit()
            continue
        await service.audit("publication.sending_intent", row)
        await db.commit()
        state = {key: value for key, value in row.checkpoint.items() if not key.startswith("_")}
        try:
            await db.refresh(row, with_for_update=True)
            await db.refresh(connection)
            await db.refresh(approval)
            if row.status != "processing":
                await db.commit()
                continue
            if not (connection.enabled and connection.verified_at
                    and approval.status == ApprovalStatus.APPROVED and approval.expires_at > clock()
                    and approval.object_id == row.id and approval.object_type == "outreach_publication"
                    and approval.requested_by_agent and approval.requested_by_agent.startswith("outreach_manual:")
                    and channel_enabled(connection.provider) and not killed()
                    and not flag("OUTREACH_KILL_SWITCH") and await entitlement(db, tenant_id, now=clock())):
                row.status, row.scheduled_at = "deferred", clock() + timedelta(minutes=15)
                await db.commit()
                continue
            credentials = json.loads(cipher.decrypt(connection.credentials_ciphertext,
                tenant_id=tenant_id, record_id=str(connection.id), purpose="credentials"))
            credentials["account_id"] = connection.account_id
            result = await asyncio.wait_for(adapter_factory(connection.provider, credentials).publish(payload, checkpoint=state), timeout=125)
        except Exception:
            result = PublishResult("unknown", checkpoint=state, reason="transport_uncertain")
        row.status = result.status if result.status in {"published", "pending", "unknown", "deferred", "failed"} else "unknown"
        if row.status == "published" and not result.provider_post_id and not (
                connection.provider == "tiktok" and result.reason == "private_publish_complete"):
            row.status = "unknown"
        row.provider_post_id = result.provider_post_id
        row.checkpoint = dict(state, **result.checkpoint)
        if result.reason:
            row.checkpoint["_last_reason"] = result.reason[:1000]
        if row.status in {"pending", "deferred"}:
            row.scheduled_at = clock() + timedelta(minutes=1)
        await service.audit("publication." + row.status, row)
        await db.commit()
        results.append({"id": str(row.id), "status": row.status})
    return results
