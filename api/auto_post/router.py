"""Tenant-owned outreach CRUD and explicit manual approval surface."""
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from sqlalchemy.exc import IntegrityError

from ...enums import LeadStatus
from ...models import (
    Deal,
    Lead,
    LeadContact,
    OutreachCampaign,
    OutreachMessage,
    ProviderConnection,
    PublicationAttempt,
)
from ...services.auto_post.capabilities import capabilities
from ...services.auto_post.crypto import EncryptionError
from ...services.auto_post.service import OutreachError, OutreachService
from .deps import db_session, require_access

router = APIRouter(prefix="/api/auto-post", tags=["auto-post"])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScoringSignals(Input):
    channels: list[Literal["email", "line", "facebook", "instagram", "whatsapp", "x", "tiktok", "youtube", "shopee", "lazada"]] = Field(default_factory=list, max_length=10)
    country: str = Field("", max_length=2)
    pain_signal: bool = False
    estimated_ad_spend_usd: float = Field(0, ge=0, le=100000000, allow_inf_nan=False)
    is_agency: bool = False
    is_influencer: bool = False


class LeadInput(Input):
    signals: ScoringSignals | None = None
    signal_provenance: str | None = Field(None, max_length=2000)
    email: EmailStr | None = None
    name: str | None = Field(None, max_length=255)
    company: str | None = Field(None, max_length=255)
    title: str | None = Field(None, max_length=255)
    website: str | None = Field(None, max_length=2048)
    country: str | None = Field(None, max_length=2)
    timezone: str | None = Field(None, max_length=64)
    source: str | None = Field(None, max_length=100)
    notes: str | None = Field(None, max_length=10000)


class ImportInput(Input):
    leads: list[LeadInput] = Field(min_length=1, max_length=500)


class ContactInput(Input):
    lead_id: UUID
    channel: Literal["email", "line", "messenger", "instagram", "whatsapp", "x"]
    address: str = Field(min_length=1, max_length=320)
    consent: bool = False
    consent_source: str | None = Field(None, max_length=2000)


class CampaignInput(Input):
    name: str = Field(min_length=1, max_length=255)
    language: Literal["en", "th", "id"] = "en"
    sender: str | None = Field(None, max_length=320)
    offer: str | None = Field(None, max_length=10000)


class ConnectionSettings(Input):
    hourly_limit: int = Field(50, ge=1, le=1000)
    daily_limit: int = Field(200, ge=1, le=10000)
    reply_alias: EmailStr | None = None
    approved_templates: list[str] = Field(default_factory=list, max_length=100)
    bounce_threshold: float = Field(0.30, gt=0, le=1)
    bounce_minimum: int = Field(20, ge=20, le=10000)


class ConnectionInput(Input):
    provider: str = Field(min_length=1, max_length=50)
    account_id: str = Field(min_length=1, max_length=255)
    credentials: dict[str, str] = Field(max_length=32)
    settings: ConnectionSettings = Field(default_factory=ConnectionSettings)


class VerifyInput(Input):
    evidence: str = Field(min_length=1, max_length=2000)
    enabled: bool = False


class EligibilityInput(Input):
    evidence: str = Field(min_length=1, max_length=2000)
    eligible: bool


class RotateConnectionInput(Input):
    credentials: dict[str, str] = Field(min_length=1, max_length=32)
    settings: ConnectionSettings | None = None


class MessageInput(Input):
    lead_id: UUID
    contact_id: UUID
    connection_id: UUID
    campaign_id: UUID | None = None
    text: str = Field(min_length=1, max_length=20000)
    subject: str = Field("", max_length=255)
    template_name: str | None = Field(None, max_length=255)
    language: Literal["en", "th", "id"] = "en"
    scheduled_at: datetime | None = None


class DealInput(Input):
    lead_id: UUID
    title: str = Field(min_length=1, max_length=255)
    amount_cents: int | None = Field(None, ge=0)
    currency: str = Field("THB", pattern=r"^[A-Za-z]{3}$")
    checkout_url: str | None = Field(None, max_length=2048)


class DealUpdate(Input):
    status: Literal["open", "won", "lost"]
    lost_reason: str | None = Field(None, max_length=2000)


class EnabledInput(Input):
    enabled: bool


class PublicationInput(Input):
    connection_id: UUID
    text: str = Field(min_length=1, max_length=20000)
    media_type: Literal["none", "image", "video"] = "none"
    media_url: str | None = Field(None, max_length=2048)
    media_base64: str | None = Field(None, max_length=27962028)
    title: str = Field("", max_length=255)
    cta_url: str | None = Field(None, max_length=2048)
    hashtags: list[str] = Field(default_factory=list, max_length=30)
    scheduled_at: datetime | None = None


class GenerateInput(Input):
    lead_id: UUID
    contact_id: UUID
    connection_id: UUID
    campaign_id: UUID
    step: int = Field(0, ge=0, le=4)
    use_ai: bool = False


class DiscoveryInput(Input):
    source: Literal["shopee", "lazada", "facebook", "instagram"]
    url: str = Field(min_length=1, max_length=2048)
    import_results: bool = False


def service_dependency(role):
    async def service(access=Depends(require_access(role)), db=Depends(db_session)):
        try:
            yield OutreachService(db, access["tenant_id"], actor=str(access["user"]["id"]))
        except OutreachError as exc:
            raise HTTPException(exc.status, str(exc)) from None
        except IntegrityError:
            raise HTTPException(409, "Record conflicts with existing tenant data") from None
        except EncryptionError:
            raise HTTPException(503, "Encryption service unavailable") from None
    return service


viewer, manager, admin = (service_dependency(role) for role in ("viewer", "manager", "admin"))


def public(row):
    result = {}
    for column in row.__table__.columns:
        if column.name in {"credentials_ciphertext", "payload_ciphertext"}:
            continue
        attribute = "metadata_" if column.name == "metadata" else column.name
        value = getattr(row, attribute)
        if column.name == "checkpoint":
            value = {key: item for key, item in (value or {}).items()
                     if key in {"container_id", "publish_id", "video_id"}}
        result[column.name] = value
    return result


@router.get("/capabilities")
async def get_capabilities(service=Depends(viewer)):
    from ...services.auto_post.billing import has_entitlement

    result = capabilities()
    result["entitled"] = await has_entitlement(service.db, service.tenant_id)
    connections = await service.list(ProviderConnection)
    for item in result["channels"]:
        item["blocked_reasons"] = []
        if not item["enabled"]:
            item["blocked_reasons"].append("channel_disabled")
        if not result["entitled"]:
            item["blocked_reasons"].append("subscription_inactive")
        if not any(row.provider == item["channel"] and row.enabled and row.verified_at for row in connections):
            item["blocked_reasons"].append("connection_inactive")
    return result


@router.get("/leads")
async def leads(limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0), service=Depends(viewer)):
    return [public(row) for row in await service.list(Lead, limit=limit, offset=offset)]


@router.post("/leads", status_code=201)
async def create_lead(body: LeadInput, service=Depends(manager)):
    return public(await service.create_lead(**body.model_dump()))


@router.post("/leads/import", status_code=201)
async def import_leads(body: ImportInput, service=Depends(manager)):
    return [public(await service.create_lead(**lead.model_dump())) for lead in body.leads]


@router.get("/leads/{identifier}")
async def get_lead(identifier: UUID, service=Depends(viewer)):
    return public(await service.get(Lead, identifier))


@router.get("/leads/{identifier}/messages")
async def lead_messages(identifier: UUID, service=Depends(viewer)):
    import json

    await service.get(Lead, identifier)
    result = []
    for row in await service.list(OutreachMessage, lead_id=identifier):
        item = public(row)
        item["payload"] = json.loads(service.cipher.decrypt(row.payload_ciphertext,
            tenant_id=service.tenant_id, record_id=str(row.id), purpose="message")) if row.payload_ciphertext else None
        result.append(item)
    return result


@router.post("/contacts", status_code=201)
async def create_contact(body: ContactInput, service=Depends(manager)):
    return public(await service.create_contact(**body.model_dump()))


@router.get("/leads/{identifier}/contacts")
async def lead_contacts(identifier: UUID, service=Depends(viewer)):
    await service.get(Lead, identifier)
    return [public(row) for row in await service.list(LeadContact, lead_id=identifier)]


@router.get("/messages")
async def all_messages(service=Depends(viewer)):
    import json

    result = []
    for row in await service.list(OutreachMessage):
        item = public(row)
        item["payload"] = json.loads(service.cipher.decrypt(row.payload_ciphertext,
            tenant_id=service.tenant_id, record_id=str(row.id), purpose="message")) if row.payload_ciphertext else None
        result.append(item)
    return result


@router.get("/campaigns")
async def campaigns(service=Depends(viewer)):
    return [public(row) for row in await service.list(OutreachCampaign)]


@router.post("/campaigns", status_code=201)
async def create_campaign(body: CampaignInput, service=Depends(manager)):
    return public(await service.create_campaign(**body.model_dump()))


@router.patch("/campaigns/{identifier}")
async def enable_campaign(identifier: UUID, body: EnabledInput, service=Depends(manager)):
    row = await service.get(OutreachCampaign, identifier)
    row.enabled = body.enabled
    await service.audit("campaign.updated", row)
    return public(row)


@router.get("/connections")
async def connections(service=Depends(viewer)):
    return [public(row) for row in await service.list(ProviderConnection)]


@router.post("/connections", status_code=201)
async def create_connection(body: ConnectionInput, service=Depends(admin)):
    return public(await service.create_connection(**body.model_dump()))


@router.post("/connections/{identifier}/verify")
async def verify_connection(identifier: UUID, body: VerifyInput, service=Depends(admin)):
    return public(await service.verify_connection(identifier, **body.model_dump()))


@router.post("/contacts/{identifier}/verify-eligibility")
async def verify_contact_eligibility(identifier: UUID, body: EligibilityInput, service=Depends(admin)):
    return public(await service.verify_contact_eligibility(identifier, **body.model_dump()))


@router.put("/connections/{identifier}")
async def rotate_connection(identifier: UUID, body: RotateConnectionInput, service=Depends(admin)):
    return public(await service.rotate_connection(identifier, **body.model_dump()))


@router.post("/messages", status_code=201)
async def create_message(body: MessageInput, service=Depends(manager)):
    return public(await service.create_message(**body.model_dump()))


@router.post("/messages/generate", status_code=201)
async def generate_message(body: GenerateInput, service=Depends(manager)):
    from datetime import timedelta

    from ...services.auto_post.drafts import generate_draft
    from ...services.auto_post.templates import SEQUENCE_DAYS

    lead = await service.get(Lead, body.lead_id)
    campaign = await service.get(OutreachCampaign, body.campaign_id)
    if not campaign.sender or not campaign.offer:
        raise OutreachError("campaign sender and offer required")
    generated = await generate_draft(service.tenant_id, dict(language=campaign.language,
        step=body.step, sender=campaign.sender, offer=campaign.offer, name=lead.name or "",
        company=lead.company or "your team"), requested=body.use_ai, cipher=service.cipher)
    draft = generated.draft
    scheduled = (lead.first_touch_at or datetime.now(UTC)) + timedelta(days=SEQUENCE_DAYS[body.step])
    row = await service.create_message(lead_id=lead.id, contact_id=body.contact_id,
        connection_id=body.connection_id, campaign_id=campaign.id, text=draft.body,
        subject=draft.subject, language=campaign.language, sequence_step=body.step, scheduled_at=scheduled)
    row.metadata_ = dict(row.metadata_, draft_source=generated.source, model=generated.model,
        input_tokens=generated.input_tokens, output_tokens=generated.output_tokens)
    return public(row)


@router.post("/messages/{identifier}/approve")
async def approve_message(identifier: UUID, service=Depends(manager)):
    return public(await service.approve_message(identifier))


@router.post("/leads/{identifier}/pause")
async def pause(identifier: UUID, service=Depends(manager)):
    return public(await service.set_paused(identifier, True))


@router.post("/leads/{identifier}/resume")
async def resume(identifier: UUID, service=Depends(manager)):
    return public(await service.set_paused(identifier, False))


@router.post("/leads/{identifier}/qualify")
async def qualify(identifier: UUID, service=Depends(manager)):
    row = await service.get(Lead, identifier)
    row.status = LeadStatus.QUALIFIED
    await service.audit("lead.qualified", row)
    return public(row)


@router.get("/deals")
async def deals(service=Depends(viewer)):
    return [public(row) for row in await service.list(Deal)]


@router.post("/deals", status_code=201)
async def create_deal(body: DealInput, service=Depends(manager)):
    return public(await service.create_deal(**body.model_dump()))


@router.patch("/deals/{identifier}")
async def update_deal(identifier: UUID, body: DealUpdate, service=Depends(manager)):
    return public(await service.set_deal_status(identifier, body.status, lost_reason=body.lost_reason))


@router.get("/stats")
async def stats(service=Depends(viewer)):
    return await service.stats()


@router.get("/publications")
async def publications(service=Depends(viewer)):
    return [public(row) for row in await service.list(PublicationAttempt)]


@router.post("/publications", status_code=201)
async def create_publication(body: PublicationInput, service=Depends(manager)):
    return public(await service.create_publication(**body.model_dump()))


@router.post("/publications/{identifier}/approve")
async def approve_publication(identifier: UUID, service=Depends(manager)):
    return public(await service.approve_publication(identifier))


@router.post("/discovery")
async def discover(body: DiscoveryInput, service=Depends(manager)):
    import os

    import httpx

    from ...services.auto_post.capabilities import flag
    from ...services.auto_post.discovery import (
        SOURCE_HOSTS,
        DiscoveryBlocked,
        DiscoveryPolicy,
        PublicDiscovery,
    )

    policy = DiscoveryPolicy(enabled=flag("OUTREACH_DISCOVERY_ENABLED") and flag(f"OUTREACH_DISCOVERY_{body.source.upper()}_ENABLED"),
        allowed_hosts=SOURCE_HOSTS[body.source], policy_ref=os.getenv(f"OUTREACH_DISCOVERY_{body.source.upper()}_POLICY_REF", ""))
    try:
          async with httpx.AsyncClient() as client:
              profiles = await PublicDiscovery(client).discover(body.source, body.url, policy)
          leads = []
          if body.import_results:
              for profile in profiles[:100]:
                  row = await service.create_lead(name=profile["name"], source=body.source,
                      website=profile["source_url"])
                  row.metadata_ = dict(row.metadata_, discovery={key: profile[key] for key in
                      ("source", "source_url", "source_id", "observed_at", "policy_ref")})
                  await service.audit("lead.discovery_imported", row)
                  leads.append(public(row))
          return {"profiles": profiles, "consent": False, "leads": leads}
    except DiscoveryBlocked as exc:
        raise HTTPException(403, str(exc)) from None


@router.post("/webhooks/{identifier}")
async def provider_webhook(identifier: UUID, request: Request, db=Depends(db_session)):
    import httpx

    from ...services.auto_post.webhooks import process_webhook

    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > 2_000_000:
            raise HTTPException(413, "Webhook body too large")
    try:
        async with httpx.AsyncClient() as client:
            return await process_webhook(db, identifier, bytes(raw), dict(request.headers), client=client)
    except OutreachError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    except EncryptionError:
        raise HTTPException(503, "Webhook verification unavailable") from None


@router.get("/webhooks/{identifier}")
async def verify_provider_webhook(identifier: UUID, request: Request, db=Depends(db_session)):
    import base64
    import hashlib
    import hmac
    import json

    from fastapi.responses import PlainTextResponse

    from ...services.auto_post.crypto import EnvelopeCipher

    connection = await db.get(ProviderConnection, identifier)
    if connection is None:
        raise HTTPException(404, "Connection not found")
    try:
        credentials = json.loads(EnvelopeCipher().decrypt(connection.credentials_ciphertext,
            tenant_id=connection.tenant_id, record_id=str(connection.id), purpose="credentials"))
    except EncryptionError:
        raise HTTPException(503, "Webhook verification unavailable") from None
    query = request.query_params
    if connection.provider in {"messenger", "instagram", "whatsapp"}:
        token = credentials.get("webhook_verify_token")
        if token and query.get("hub.mode") == "subscribe" and hmac.compare_digest(query.get("hub.verify_token", ""), token):
            return PlainTextResponse(query.get("hub.challenge", ""))
    if connection.provider == "x" and query.get("crc_token") and credentials.get("webhook_secret"):
        digest = hmac.new(credentials["webhook_secret"].encode(), query["crc_token"].encode(), hashlib.sha256).digest()
        return {"response_token": "sha256=" + base64.b64encode(digest).decode()}
    raise HTTPException(403, "Invalid webhook verification")
