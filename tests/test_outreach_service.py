"""Outreach integration tests use a unique disposable PostgreSQL database."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from . import test_migration_baseline as migration_helpers

migration_database = migration_helpers.migration_database


@pytest.fixture
async def outreach_sessions(migration_database):
    from revenue_os.models import Base

    url, sync_engine = migration_database
    Base.metadata.create_all(sync_engine)
    engine = create_async_engine(url)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def cipher():
    from revenue_os.services.auto_post.crypto import EnvelopeCipher

    return EnvelopeCipher(lambda: b"k" * 32)


async def seeded(service):
    lead = await service.create_lead(email="alice@example.test", timezone="UTC")
    contact = await service.create_contact(lead.id, channel="email", address=lead.email,
                                           consent=True, consent_source="signed opt-in")
    connection = await service.create_connection(provider="email", account_id="sender",
        credentials={"access_token": "test-token", "from_email": "sender@example.test", "webhook_secret": "test"},
        settings={"reply_alias": "reply@example.test"})
    message = await service.create_message(lead_id=lead.id, contact_id=contact.id,
        connection_id=connection.id, text="A private draft", subject="Hello")
    return lead, contact, connection, message


async def test_service_scopes_objects_and_requires_object_approval(outreach_sessions, cipher):
    from revenue_os.models import Approval, OutreachMessage
    from revenue_os.services.auto_post.service import OutreachError, OutreachService

    async with outreach_sessions() as db:
        one = OutreachService(db, "one", cipher=cipher, actor="manager")
        lead, _, _, message = await seeded(one)
        await db.commit()
        assert b"private" not in message.payload_ciphertext
        assert message.retention_until is not None
        other = OutreachService(db, "two", cipher=cipher)
        with pytest.raises(OutreachError, match="not found"):
            await other.get(OutreachMessage, message.id)
        await one.approve_message(message.id)
        approval = await db.get(Approval, message.approval_id)
        assert approval.object_id == message.id
        assert approval.object_type == "outreach_message"
        assert message.status == "queued"
        assert lead.sequence_paused is True  # Approval cannot silently resume a lead.


async def test_reply_pauses_cancels_and_persists_optout(outreach_sessions, cipher):
    from revenue_os.models import OutreachSuppression
    from revenue_os.services.auto_post.service import OutreachService

    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead, contact, connection, message = await seeded(service)
        await service.approve_message(message.id)
        await service.set_paused(lead.id, False)
        await service.record_inbound(connection.id, contact.address, "หยุด ติดต่อฉัน",
                                     event_id="reply-1", now=datetime.now(UTC))
        await db.refresh(message)
        assert lead.sequence_paused is True
        assert message.status == "cancelled"
        assert await db.scalar(select(OutreachSuppression.id)) is not None
        assert contact.consent is True  # Inbound is never used to create consent.


async def test_contact_requires_explicit_consent_evidence(outreach_sessions, cipher):
    from revenue_os.services.auto_post.service import OutreachError, OutreachService

    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead = await service.create_lead()
        with pytest.raises(OutreachError, match="evidence"):
            await service.create_contact(lead.id, channel="email", address="a@example.test",
                                         consent=True)


@pytest.mark.parametrize("enabled,expected_calls", [(False, 0), (True, 1)])
async def test_dispatch_policy_and_unknown_are_not_retried(outreach_sessions, cipher, monkeypatch, enabled, expected_calls):
    from revenue_os.services.auto_post.channels.messages import MessageResult
    from revenue_os.services.auto_post.sequencer import send_due
    from revenue_os.services.auto_post.service import OutreachService

    monkeypatch.setenv("OUTREACH_ENABLED", str(enabled).lower())
    monkeypatch.setenv("OUTREACH_EMAIL_ENABLED", "true")
    class Adapter:
        calls = 0
        async def send(self, payload, *, idempotency_key):
            self.calls += 1
            return MessageResult("unknown", reason="transport_uncertain")
    class Limiter:
        async def acquire(self, *args, **kwargs):
            return True
    async def entitled(*args, **kwargs):
        return True
    adapter = Adapter()
    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead, _, connection, message = await seeded(service)
        await service.verify_connection(connection.id, evidence="admin checked sender", enabled=True)
        await service.set_paused(lead.id, False)
        await service.approve_message(message.id)
        await db.commit()
        for _ in range(2):
            await send_due(db, "one", cipher=cipher, adapter_factory=lambda *args: adapter,
                rate_limiter=Limiter(), entitlement=entitled, killed=lambda: False,
                now=datetime(2026, 9, 7, 12, tzinfo=UTC))
        await db.refresh(message)
        assert adapter.calls == expected_calls
        assert message.status == ("unknown" if enabled else "deferred")


@pytest.mark.parametrize("message_payload", [{"type": "text", "text": "STOP"}, {"type": "image"}])
async def test_signed_reply_replay_and_invalid_signature(outreach_sessions, cipher, message_payload):
    import base64
    import hashlib
    import hmac
    import json

    from revenue_os.models import OutreachMessage
    from revenue_os.services.auto_post.service import OutreachError, OutreachService
    from revenue_os.services.auto_post.webhooks import process_webhook

    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead = await service.create_lead()
        contact = await service.create_contact(lead.id, channel="line", address="recipient")
        connection = await service.create_connection(provider="line", account_id="bot",
            credentials={"webhook_secret": "secret", "access_token": "test"})
        await service.set_paused(lead.id, False)
        await db.commit()
        raw = json.dumps({"destination": "bot", "events": [{"webhookEventId": "event-1",
            "type": "message", "source": {"userId": "recipient"},
            "message": {"id": "message-1", **message_payload}}]}).encode()
        with pytest.raises(OutreachError, match="signature"):
            await process_webhook(db, connection.id, raw, {"x-line-signature": "bad"}, cipher=cipher)
        assert lead.sequence_paused is False
        signature = base64.b64encode(hmac.new(b"secret", raw, hashlib.sha256).digest()).decode()
        for _ in range(2):
            await process_webhook(db, connection.id, raw, {"x-line-signature": signature}, cipher=cipher)
            await db.commit()
        await db.refresh(lead)
        await db.refresh(contact)
        assert lead.sequence_paused is True and contact.consent is False
        assert len(list((await db.scalars(select(OutreachMessage))).all())) == 1


def test_provider_numeric_timestamp_does_not_reopen_reply_window():
    from revenue_os.services.auto_post.webhooks import event_time

    then = datetime(2026, 1, 1, tzinfo=UTC)
    assert event_time(str(int(then.timestamp())), datetime.now(UTC)) == then
    for invalid in (None, "invalid", "2026-01-01T00:00:00", "2099-01-01T00:00:00Z"):
        assert event_time(invalid, datetime.now(UTC)) == datetime(1970, 1, 1, tzinfo=UTC)


async def test_deferred_approval_and_closed_deal_lifecycle(outreach_sessions, cipher):
    from revenue_os.enums import LeadStatus
    from revenue_os.services.auto_post.service import OutreachService

    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead, _, _, message = await seeded(service)
        message.status = "deferred"
        await service.approve_message(message.id)
        await service.set_paused(lead.id, False)
        deal = await service.create_deal(lead.id, title="Sale")
        await service.set_deal_status(deal.id, "won")
        await db.refresh(message)
        assert lead.status == LeadStatus.CONVERTED and lead.sequence_paused
        assert message.status == "cancelled"


def test_svix_signature_checks_timestamp_and_body():
    import base64
    import hashlib
    import hmac

    from revenue_os.services.auto_post.service import OutreachError
    from revenue_os.services.auto_post.webhooks import verify_signature

    now = datetime.now(UTC)
    stamp = str(int(now.timestamp()))
    raw, key = b'{"type":"email.received"}', b"test-key"
    secret = "whsec_" + base64.b64encode(key).decode()
    signature = base64.b64encode(hmac.new(key, f"event-1.{stamp}.".encode() + raw, hashlib.sha256).digest()).decode()
    headers = {"svix-id": "event-1", "svix-timestamp": stamp, "svix-signature": "v1," + signature}
    verify_signature("email", secret, raw, headers, now=now)
    with pytest.raises(OutreachError):
        verify_signature("email", secret, raw + b" ", headers, now=now)
    with pytest.raises(OutreachError):
        verify_signature("email", secret, raw, headers | {"svix-timestamp": "1"}, now=now)


async def test_resend_fetches_missing_body_once_and_validates_alias(outreach_sessions, cipher):
    import base64
    import hashlib
    import hmac
    import json

    import httpx

    from revenue_os.services.auto_post.service import OutreachError, OutreachService
    from revenue_os.services.auto_post.webhooks import process_webhook

    calls = []
    def transport(request):
        calls.append(str(request.url))
        return httpx.Response(200, json={"id": "received-1", "from": "alice@example.test",
            "to": ["reply@example.test"], "text": "STOP"})
    key, now = b"key", datetime.now(UTC)
    async with outreach_sessions() as db, httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        service = OutreachService(db, "one", cipher=cipher)
        lead, _, connection, _ = await seeded(service)
        connection.settings = {"reply_alias": "reply@example.test"}
        connection.credentials_ciphertext = cipher.encrypt(json.dumps({"access_token": "test",
            "webhook_secret": "whsec_" + base64.b64encode(key).decode()}).encode(),
            tenant_id="one", record_id=str(connection.id), purpose="credentials")
        await db.commit()
        def signed(recipient, identifier):
            raw = json.dumps({"type": "email.received", "data": {"email_id": "received-1",
                "from": "alice@example.test", "to": [recipient]}}).encode()
            stamp = str(int(now.timestamp()))
            signature = base64.b64encode(hmac.new(key, f"{identifier}.{stamp}.".encode() + raw, hashlib.sha256).digest()).decode()
            return raw, {"svix-id": identifier, "svix-timestamp": stamp, "svix-signature": "v1," + signature}
        raw, headers = signed("wrong@example.test", "wrong")
        with pytest.raises(OutreachError, match="recipient mismatch"):
            await process_webhook(db, connection.id, raw, headers, cipher=cipher, client=client, now=now)
        raw, headers = signed("reply@example.test", "right")
        for _ in range(2):
            await process_webhook(db, connection.id, raw, headers, cipher=cipher, client=client, now=now)
            await db.commit()
        assert calls == ["https://api.resend.com/emails/receiving/received-1"]
        await db.refresh(lead)
        assert lead.sequence_paused is True


async def test_publication_resumes_checkpoint_and_never_republishes(outreach_sessions, cipher, monkeypatch):
    from datetime import timedelta

    from revenue_os.services.auto_post.channels.publishers import PublishResult
    from revenue_os.services.auto_post.sequencer import publish_due
    from revenue_os.services.auto_post.service import OutreachService

    monkeypatch.setenv("OUTREACH_ENABLED", "true")
    monkeypatch.setenv("OUTREACH_INSTAGRAM_ENABLED", "true")
    class Adapter:
        checkpoints = []
        async def publish(self, payload, *, checkpoint):
            self.checkpoints.append(dict(checkpoint))
            return PublishResult("published", provider_post_id="post-1") if checkpoint else PublishResult("pending", checkpoint={"container_id": "container-1"})
    class Limiter:
        async def acquire(self, *args, **kwargs):
            return True
    async def entitled(*args, **kwargs):
        return True
    adapter, now = Adapter(), datetime.now(UTC)
    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher, actor="admin")
        connection = await service.create_connection(provider="instagram", account_id="business", credentials={"access_token": "test"})
        await service.verify_connection(connection.id, evidence="manual permission check", enabled=True)
        row = await service.create_publication(connection_id=connection.id, text="Hello", media_type="image", media_url="https://example.com/image.png")
        await service.approve_publication(row.id)
        await db.commit()
        for offset in (0, 2, 4):
            await publish_due(db, "one", cipher=cipher, adapter_factory=lambda *args: adapter,
                rate_limiter=Limiter(), entitlement=entitled, killed=lambda: False,
                now=now + timedelta(minutes=offset))
        await db.refresh(row)
        assert row.status == "published" and row.provider_post_id == "post-1"
        assert adapter.checkpoints == [{}, {"container_id": "container-1"}]


async def test_dispatch_rechecks_live_clock_before_provider(outreach_sessions, cipher, monkeypatch):
    from datetime import timedelta

    from revenue_os.services.auto_post.sequencer import send_due
    from revenue_os.services.auto_post.service import OutreachService

    monkeypatch.setenv("OUTREACH_ENABLED", "true")
    monkeypatch.setenv("OUTREACH_EMAIL_ENABLED", "true")
    clock = [datetime(2026, 9, 7, 17, 59, 59, tzinfo=UTC)]
    class Limiter:
        async def acquire(self, *args, **kwargs):
            clock[0] += timedelta(seconds=2)
            return True
    async def entitled(*args, **kwargs):
        return True
    calls = []
    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead, _, connection, message = await seeded(service)
        await service.verify_connection(connection.id, evidence="manual", enabled=True)
        await service.set_paused(lead.id, False)
        await service.approve_message(message.id)
        await db.commit()
        await send_due(db, "one", cipher=cipher, adapter_factory=lambda *args: calls.append(args),
            rate_limiter=Limiter(), entitlement=entitled, killed=lambda: False,
            clock=lambda: clock[0])
        assert calls == []


async def test_sequence_completion_enters_nurture(outreach_sessions, cipher):
    from revenue_os.enums import LeadStatus
    from revenue_os.services.auto_post.sequencer import next_draft
    from revenue_os.services.auto_post.service import OutreachService

    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead, contact, _, message = await seeded(service)
        message.sequence_step = 4
        lead.sequence_paused = False
        lead.next_step_at = datetime.now(UTC)
        await next_draft(service, message, lead, contact, datetime.now(UTC))
        assert lead.status == LeadStatus.NURTURE
        assert lead.sequence_paused and lead.next_step_at is None


async def test_youtube_bounded_bytes_reach_publisher(outreach_sessions, cipher, monkeypatch):
    import base64

    from revenue_os.services.auto_post.channels.publishers import PublishResult
    from revenue_os.services.auto_post.sequencer import publish_due
    from revenue_os.services.auto_post.service import OutreachError, OutreachService

    monkeypatch.setenv("OUTREACH_ENABLED", "true")
    monkeypatch.setenv("OUTREACH_YOUTUBE_ENABLED", "true")
    received = []
    class Adapter:
        async def publish(self, payload, *, checkpoint):
            received.append(payload.media_bytes)
            return PublishResult("published", provider_post_id="video-1")
    class Limiter:
        async def acquire(self, *args, **kwargs):
            return True
    async def entitled(*args, **kwargs):
        return True
    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        connection = await service.create_connection(provider="youtube", account_id="channel", credentials={"access_token": "test"})
        await service.verify_connection(connection.id, evidence="manual", enabled=True)
        with pytest.raises(OutreachError, match="base64"):
            await service.create_publication(connection_id=connection.id, text="Video", media_type="video", media_base64="***")
        row = await service.create_publication(connection_id=connection.id, text="Video", media_type="video", media_base64=base64.b64encode(b"video bytes").decode())
        await service.approve_publication(row.id)
        await db.commit()
        await publish_due(db, "one", cipher=cipher, adapter_factory=lambda *args: Adapter(), rate_limiter=Limiter(), entitlement=entitled, killed=lambda: False)
        assert received == [b"video bytes"]


async def test_campaign_and_reply_readiness_block_dispatch_and_retention(outreach_sessions, cipher, monkeypatch):
    from datetime import timedelta

    from revenue_os.services.auto_post.sequencer import facts, purge_retention
    from revenue_os.services.auto_post.service import OutreachService

    monkeypatch.setenv("OUTREACH_ENABLED", "true")
    monkeypatch.setenv("OUTREACH_EMAIL_ENABLED", "true")
    async def entitled(*args, **kwargs):
        return True
    now = datetime(2026, 9, 7, 12, tzinfo=UTC)
    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead, _, connection, row = await seeded(service)
        await service.verify_connection(connection.id, evidence="manual", enabled=True)
        await service.approve_message(row.id)
        await service.set_paused(lead.id, False)
        campaign = await service.create_campaign(name="Disabled", sender="Sam", offer="help")
        row.campaign_id = campaign.id
        await db.flush()
        decision, *_ = await facts(service, row, now=now, entitlement=entitled, killed=lambda: False)
        assert not decision.allowed
        campaign.enabled = True
        connection.settings = {}
        await db.flush()
        decision, *_ = await facts(service, row, now=now, entitlement=entitled, killed=lambda: False)
        assert not decision.allowed
        row.retention_until = now - timedelta(days=1)
        await db.flush()
        assert await purge_retention(db, now=now) == 0
        row.status = "cancelled"
        await db.flush()
        assert await purge_retention(db, now=now) == 1


async def test_signed_bounce_circuit_disables_connection(outreach_sessions, cipher):
    import base64
    import hashlib
    import hmac
    import json

    from revenue_os.services.auto_post.service import OutreachService
    from revenue_os.services.auto_post.webhooks import process_webhook

    now, key = datetime.now(UTC), b"bounce-test-key"
    secret = "whsec_" + base64.b64encode(key).decode()
    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher)
        lead, contact, connection, first = await seeded(service)
        await service.rotate_connection(connection.id, credentials={"webhook_secret": secret})
        await service.verify_connection(connection.id, evidence="manual", enabled=True)
        rows = [first]
        for _ in range(19):
            rows.append(await service.create_message(lead_id=lead.id, contact_id=contact.id,
                connection_id=connection.id, text="Previously attempted"))
        for index, row in enumerate(rows):
            row.status, row.attempt_count, row.provider_message_id = "sent", 1, f"sent-{index}"
        await db.commit()
        for index in range(6):
            raw = json.dumps({"type": "email.bounced", "data": {"email_id": f"sent-{index}"}}).encode()
            event_id, stamp = f"bounce-{index}", str(int(now.timestamp()))
            signature = base64.b64encode(hmac.new(key, f"{event_id}.{stamp}.".encode() + raw, hashlib.sha256).digest()).decode()
            headers = {"svix-id": event_id, "svix-timestamp": stamp, "svix-signature": "v1," + signature}
            await process_webhook(db, connection.id, raw, headers, cipher=cipher, now=now)
            await db.commit()
        await db.refresh(connection)
        assert connection.enabled is False
        from revenue_os.models import WebhookEvent
        from revenue_os.services.auto_post.service import OutreachError
        raw = json.dumps({"type": "email.delivered", "data": {"email_id": "not-persisted-yet"}}).encode()
        event_id, stamp = "early-delivery", str(int(now.timestamp()))
        signature = base64.b64encode(hmac.new(key, f"{event_id}.{stamp}.".encode() + raw, hashlib.sha256).digest()).decode()
        with pytest.raises(OutreachError) as error:
            await process_webhook(db, connection.id, raw, {"svix-id": event_id, "svix-timestamp": stamp,
                "svix-signature": "v1," + signature}, cipher=cipher, now=now)
        assert error.value.status == 503
        connection_id = connection.id
        await db.rollback()
        dedupe_key = hashlib.sha256(f"{connection_id}:{event_id}".encode()).hexdigest()
        assert await db.scalar(select(WebhookEvent.id).where(WebhookEvent.event_id == dedupe_key)) is None


async def test_publication_approval_waits_for_claim_and_rejects(outreach_sessions, cipher):
    import asyncio

    from sqlalchemy import text

    from revenue_os.models import PublicationAttempt
    from revenue_os.services.auto_post.service import OutreachError, OutreachService

    async with outreach_sessions() as setup:
        service = OutreachService(setup, "one", cipher=cipher)
        connection = await service.create_connection(provider="instagram", account_id="page", credentials={"access_token": "test"})
        row = await service.create_publication(connection_id=connection.id, text="Review")
        identifier = row.id
        await setup.commit()
    async with outreach_sessions() as claimant, outreach_sessions() as reviewer, outreach_sessions() as observer:
        # Prime stale ORM state before the worker's uncommitted claim.
        await reviewer.get(PublicationAttempt, identifier)
        reviewer_pid = await reviewer.scalar(text("SELECT pg_backend_pid()"))
        from sqlalchemy import update
        await claimant.execute(update(PublicationAttempt).where(PublicationAttempt.id == identifier).values(status="processing"))
        pending = asyncio.create_task(OutreachService(reviewer, "one", cipher=cipher).approve_publication(identifier))
        waiting = False
        for _ in range(100):
            waiting = await observer.scalar(text("SELECT wait_event_type='Lock' FROM pg_stat_activity WHERE pid=:pid"), {"pid": reviewer_pid})
            await observer.commit()
            if waiting or pending.done():
                break
            await asyncio.sleep(0.01)
        assert waiting, "approval must wait on the publication row lock"
        await claimant.commit()
        with pytest.raises(OutreachError, match="current state"):
            await pending
        await reviewer.rollback()
        assert (await observer.get(PublicationAttempt, identifier)).status == "processing"


async def test_webhook_prelocks_all_leads_before_audit(outreach_sessions, cipher, monkeypatch):
    import base64
    import hashlib
    import hmac
    import json

    from revenue_os.services.auto_post import service as services
    from revenue_os.services.auto_post import webhooks

    seen, expected = set(), set()
    original_lock, original_audit = services.lead_lock, services.OutreachService.audit
    async def tracked_lock(db, tenant, identifier):
        await original_lock(db, tenant, identifier)
        seen.add(identifier)
    async def checked_audit(service, action, row):
        if action == "reply.received":
            assert expected <= seen, "all batch lead locks must precede the global audit lock"
        return await original_audit(service, action, row)
    monkeypatch.setattr(services, "lead_lock", tracked_lock)
    monkeypatch.setattr(webhooks, "lead_lock", tracked_lock, raising=False)
    monkeypatch.setattr(services.OutreachService, "audit", checked_audit)
    async with outreach_sessions() as db:
        service = services.OutreachService(db, "one", cipher=cipher)
        connection = await service.create_connection(provider="line", account_id="bot", credentials={"webhook_secret": "secret"})
        for index in range(2):
            lead = await service.create_lead(name=f"Lead {index}")
            expected.add(lead.id)
            await service.create_contact(lead.id, channel="line", address=f"user-{index}")
        await db.commit()
        raw = json.dumps({"destination": "bot", "events": [{"type": "message", "webhookEventId": f"event-{i}",
            "source": {"userId": f"user-{i}"}, "message": {"type": "text", "text": "Hi"}} for i in range(2)]}).encode()
        signature = base64.b64encode(hmac.new(b"secret", raw, hashlib.sha256).digest()).decode()
        await webhooks.process_webhook(db, connection.id, raw, {"x-line-signature": signature}, cipher=cipher)


async def test_manual_x_eligibility_never_grants_consent(outreach_sessions, cipher, monkeypatch):
    from revenue_os.services.auto_post.sequencer import facts
    from revenue_os.services.auto_post.service import OutreachError, OutreachService

    monkeypatch.setenv("OUTREACH_ENABLED", "true")
    monkeypatch.setenv("OUTREACH_X_ENABLED", "true")
    async def entitled(*args, **kwargs):
        return True
    async with outreach_sessions() as db:
        service = OutreachService(db, "one", cipher=cipher, actor="admin")
        lead = await service.create_lead(timezone="UTC")
        contact = await service.create_contact(lead.id, channel="x", address="recipient")
        connection = await service.create_connection(provider="x", account_id="account", credentials={"webhook_secret": "secret"})
        await service.verify_connection(connection.id, evidence="permissions checked", enabled=True)
        row = await service.create_message(lead_id=lead.id, contact_id=contact.id, connection_id=connection.id, text="Hello")
        await service.approve_message(row.id)
        await service.set_paused(lead.id, False)
        with pytest.raises(OutreachError):
            await service.verify_contact_eligibility(contact.id, evidence=" ", eligible=True)
        await service.verify_contact_eligibility(contact.id, evidence="Verified recipient permits messages", eligible=True)
        decision, *_ = await facts(service, row, now=datetime(2026, 9, 7, 12, tzinfo=UTC), entitlement=entitled, killed=lambda: False)
        assert not decision.allowed and contact.consent is False
        contact.consent, contact.consent_source = True, "Separate signed opt-in"
        await db.flush()
        decision, *_ = await facts(service, row, now=datetime(2026, 9, 7, 12, tzinfo=UTC), entitlement=entitled, killed=lambda: False)
        assert decision.allowed
        assert lead.metadata_["contact_eligibility"][str(contact.id)]["evidence"] == "Verified recipient permits messages"
        line = await service.create_contact(lead.id, channel="line", address="line-user")
        await service.verify_contact_eligibility(line.id, evidence="Friendship verified", eligible=True)
        assert line.is_friend and not line.consent and line.last_inbound_at is None
