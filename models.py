"""
Revenue OS Models
All SQLAlchemy models for Revenue OS v10 integrated with Graxia OS
Enterprise-grade with idempotency, audit trails, and RLS support
"""
from datetime import datetime
from typing import Optional, List
from uuid import uuid4
from decimal import Decimal

from sqlalchemy import (
    Column, String, Integer, Numeric, Text, DateTime, Date, Boolean,
    ForeignKey, ForeignKeyConstraint, UniqueConstraint, Index, CheckConstraint, JSON, Float,
    LargeBinary, Enum as SAEnum, func, text
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

# Import Base from existing Graxia database (single source of truth)
from graxia.database import Base

from .enums import (
    OrderStatus, DeliveryStatus, ProductStatus, ProductType,
    LeadStatus, ContentStatus, ApprovalStatus, EmailStatus,
    CampaignStatus, IncidentSeverity, RefundStatus, LedgerEntryType,
    AgentType, BWCPMessageType, ValueType, AutonomyMode, RuleType,
    ChannelType, SupplierStatus, AffiliateStatus,
)
# ══════════════════════════════════════════════════════════════════
# AUTH MODELS - JWT Token Denylist



class User(Base):

    """User accounts - persisted credentials for dashboard + API auth.

    Added in migration 008 (previously the standalone user store was an
    in-memory dict in services/auth_service.py, which lost every account
    on process restart). The dict remains as a read-through cache for
    tests; the DB row is the source of truth across restarts.
    """

    __tablename__ = "revenue_os_users"

    __table_args__ = (

        UniqueConstraint("email", name="uq_users_email"),

        Index("ix_users_role", "role"),

    )



    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)

    email = mapped_column(String(320), nullable=False)

    name = mapped_column(String(255), nullable=True)

    hashed_password = mapped_column(String(255), nullable=False)

    role = mapped_column(String(50), nullable=False, default="viewer")

    is_active = mapped_column(Boolean, nullable=False, default=True)

    tenant_id = mapped_column(String(64), nullable=True)

    created_at = mapped_column(DateTime(timezone=True), server_default=func.now())

    updated_at = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class TokenRevocation(Base):
    """JWT token denylist - tracks revoked JTIs for logout/kill-switch."""
    __tablename__ = "revenue_os_token_revocations"
    __table_args__ = (
        UniqueConstraint("jti", name="uq_token_revocation_jti"),
        Index("ix_token_revocation_expires_at", "expires_at"),
    )

    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    jti = mapped_column(String(36), nullable=False)
    user_id = mapped_column(String(64), nullable=True)
    reason = mapped_column(String(50), default="logout")
    revoked_at = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at = mapped_column(DateTime(timezone=True))


# FINANCIAL CORE MODELS
# ══════════════════════════════════════════════════════════════════

class Order(Base):
    """
    Order records - idempotent via (platform, platform_order_id) unique constraint
    """
    __tablename__ = "revenue_os_orders"
    __table_args__ = (
        UniqueConstraint("platform", "platform_order_id", name="uq_orders_platform_order"),
        UniqueConstraint("idempotency_key", name="uq_orders_idempotency_key"),
        Index("ix_orders_customer_email", "customer_email"),
        Index("ix_orders_status", "status"),
        Index("ix_orders_created_at", "created_at"),
        Index("ix_orders_product_status", "product_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)  # Multi-tenant isolation
    platform: Mapped[str] = mapped_column(String(50), nullable=False)  # "stripe" | "gumroad" | "manual"
    platform_order_id: Mapped[str] = mapped_column(String(255), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(
        String(255), nullable=False, default=lambda: f"auto:{uuid4()}"
    )

    customer_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_customers.id"))
    customer_email: Mapped[str] = mapped_column(String(320), nullable=False)
    customer_name: Mapped[Optional[str]] = mapped_column(String(255))

    product_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id"))

    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="THB")

    status: Mapped[OrderStatus] = mapped_column(SAEnum(OrderStatus), default=OrderStatus.PENDING)
    saga_state: Mapped[Optional[str]] = mapped_column(String(100), default="created")

    stripe_payment_intent: Mapped[Optional[str]] = mapped_column(String(255))
    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)
    notes: Mapped[Optional[str]] = mapped_column(Text)

    purchased_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class LedgerEntry(Base):
    """
    Append-only financial ledger - never UPDATE, only INSERT
    """
    __tablename__ = "revenue_os_ledger_entries"

    tenant_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)  # Multi-tenant
    __table_args__ = (
        CheckConstraint("amount_cents != 0", name="ck_ledger_nonzero"),
        Index("ix_ledger_order_id", "order_id"),
        Index("ix_ledger_entry_type", "entry_type"),
        Index("ix_ledger_created_at", "created_at"),
        Index("ix_ledger_tenant_id", "tenant_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"), nullable=False)
    entry_type: Mapped[LedgerEntryType] = mapped_column(SAEnum(LedgerEntryType))
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="THB")
    description: Mapped[Optional[str]] = mapped_column(Text)
    stripe_balance_transaction_id: Mapped[Optional[str]] = mapped_column(String(255))
    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Refund(Base):
    """
    Refund events
    """
    __tablename__ = "revenue_os_refunds"
    __table_args__ = (
        UniqueConstraint("platform", "platform_refund_id", name="uq_refund_platform_refund_id"),
        Index("ix_refunds_order_id", "order_id"),
        Index("ix_refund_order_status", "order_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"), nullable=False)
    customer_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_customers.id"))

    platform: Mapped[str] = mapped_column(String(50), nullable=False, default="manual")
    platform_refund_id: Mapped[Optional[str]] = mapped_column(String(255))

    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="THB")
    reason: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[RefundStatus] = mapped_column(SAEnum(RefundStatus), default=RefundStatus.PROCESSED)

    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Entitlement(Base):
    """
    Customer entitlements/access grants
    """
    __tablename__ = "revenue_os_entitlements"
    __table_args__ = (
        Index("ix_entitlements_customer_email", "customer_email"),
        Index("ix_entitlements_product_key", "product_key"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"), nullable=False)
    customer_email: Mapped[str] = mapped_column(String(320), nullable=False)
    product_key: Mapped[str] = mapped_column(String(255), nullable=False)

    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)


class Subscription(Base):
    """SaaS subscription (P2-10). One active row per customer; Stripe is source of
    truth for billing, this row mirrors lifecycle for entitlements/reporting."""
    __tablename__ = "revenue_os_subscriptions"
    __table_args__ = (
        UniqueConstraint("stripe_subscription_id", name="uq_subscriptions_stripe_id"),
        Index("ix_subscriptions_customer_email", "customer_email"),
        Index("ix_subscriptions_status", "status"),
        Index("uq_outreach_subscription_open", "tenant_id", "product_key", unique=True,
              postgresql_where=text("product_key = 'active_outreach' AND status NOT IN ('canceled','expired','incomplete_expired')")),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    customer_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_customers.id"))
    customer_email: Mapped[str] = mapped_column(String(320), nullable=False)

    plan: Mapped[str] = mapped_column(String(50), nullable=False)  # standard | enterprise
    status: Mapped[str] = mapped_column(String(30), default="active")  # active|canceled|past_due
    stripe_subscription_id: Mapped[str] = mapped_column(String(255), nullable=False)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(64))
    product_key: Mapped[Optional[str]] = mapped_column(String(64))
    stripe_customer_id: Mapped[Optional[str]] = mapped_column(String(255))
    stripe_price_id: Mapped[Optional[str]] = mapped_column(String(255))
    checkout_session_id: Mapped[Optional[str]] = mapped_column(String(255), unique=True)
    checkout_url: Mapped[Optional[str]] = mapped_column(Text)
    checkout_success_url: Mapped[Optional[str]] = mapped_column(Text)
    checkout_cancel_url: Mapped[Optional[str]] = mapped_column(Text)

    price_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="THB")

    current_period_end: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    canceled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# ══════════════════════════════════════════════════════════════════
# PRODUCT & CUSTOMER MODELS
# ══════════════════════════════════════════════════════════════════

class Product(Base):
    """
    Digital products and services
    """
    __tablename__ = "revenue_os_products"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_products_slug"),
        Index("ix_products_status", "status"),
        Index("ix_products_type", "type"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)  # Multi-tenant
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False)
    type: Mapped[ProductType] = mapped_column(SAEnum(ProductType), default=ProductType.LOW_TICKET)

    price_cents: Mapped[Optional[int]] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3), default="THB")
    status: Mapped[ProductStatus] = mapped_column(SAEnum(ProductStatus), default=ProductStatus.IDEA)

    promise: Mapped[Optional[str]] = mapped_column(Text)
    target_audience: Mapped[Optional[str]] = mapped_column(Text)
    pain_points: Mapped[Optional[str]] = mapped_column(Text)
    deliverables: Mapped[Optional[str]] = mapped_column(Text)

    stripe_price_id: Mapped[Optional[str]] = mapped_column(String(255))
    stripe_payment_link_url: Mapped[Optional[str]] = mapped_column(String(500))
    gumroad_url: Mapped[Optional[str]] = mapped_column(String(500))

    fulfillment_url: Mapped[Optional[str]] = mapped_column(String(1000))
    fulfillment_instructions: Mapped[Optional[str]] = mapped_column(Text)

    # Phase 2: physical fulfillment (POD/dropship)
    supplier: Mapped[Optional[str]] = mapped_column(String(100))
    supplier_cost_cents: Mapped[Optional[int]] = mapped_column(Integer)
    is_physical: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Customer(Base):
    """
    Customer records
    """
    __tablename__ = "revenue_os_customers"
    __table_args__ = (
        UniqueConstraint("email", name="uq_customers_email"),
        Index("ix_customers_stripe_id", "stripe_customer_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)  # Multi-tenant
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[Optional[str]] = mapped_column(String(255))

    stripe_customer_id: Mapped[Optional[str]] = mapped_column(String(255))
    total_spent_cents: Mapped[int] = mapped_column(Integer, default=0)

    first_purchase_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_purchase_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    tags: Mapped[Optional[dict]] = mapped_column(JSONB, default=list)
    notes: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())



# ══════════════════════════════════════════════════════════════════
# LEAD & CAMPAIGN MODELS
# ══════════════════════════════════════════════════════════════════

class Lead(Base):
    """
    Lead records with scoring
    """
    __tablename__ = "revenue_os_leads"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_leads_tenant_id"),
        Index("uq_leads_tenant_email", "tenant_id", text("lower(email)"),
              unique=True, postgresql_where=text("email IS NOT NULL")),
        Index("ix_leads_status", "status"),
        Index("ix_leads_score", "score"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[str] = mapped_column(
        String(64), nullable=False, default="__legacy_unassigned__",
        server_default="__legacy_unassigned__",
    )
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    name: Mapped[Optional[str]] = mapped_column(String(255))

    company: Mapped[str | None] = mapped_column(String(255))
    title: Mapped[str | None] = mapped_column(String(255))
    website: Mapped[str | None] = mapped_column(String(2048))
    country: Mapped[str | None] = mapped_column(String(2))
    timezone: Mapped[str | None] = mapped_column(String(64))
    first_touch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_touch_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_step_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sequence_step: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    sequence_paused: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="true")
    metadata_: Mapped[dict] = mapped_column("metadata", JSONB, nullable=False, default=dict, server_default="{}")

    source: Mapped[Optional[str]] = mapped_column(String(100))
    lead_magnet_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_lead_magnets.id"))

    tags: Mapped[Optional[dict]] = mapped_column(JSONB, default=list)
    score: Mapped[float] = mapped_column(Float, default=0.0)
    score_rationale: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[LeadStatus] = mapped_column(SAEnum(LeadStatus), default=LeadStatus.NEW)

    notes: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ProviderConnection(Base):
    """Encrypted provider account credentials, explicitly enabled per tenant."""

    __tablename__ = "revenue_os_provider_connections"
    __table_args__ = (
        UniqueConstraint("tenant_id", "provider", "account_id", name="uq_provider_connection_account"),
        UniqueConstraint("tenant_id", "id", name="uq_provider_connection_tenant_id"),
    )
    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id = mapped_column(String(64), nullable=False)
    provider = mapped_column(String(50), nullable=False)
    account_id = mapped_column(String(255), nullable=False)
    credentials_ciphertext = mapped_column(LargeBinary, nullable=False)
    settings = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    enabled = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    verified_at = mapped_column(DateTime(timezone=True), nullable=True)
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class LeadContact(Base):
    """Tenant-owned contact address with opt-in evidence and inbound context."""

    __tablename__ = "revenue_os_lead_contacts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "channel", "address", name="uq_lead_contact_address"),
        UniqueConstraint("tenant_id", "id", name="uq_lead_contact_tenant_id"),
        UniqueConstraint("tenant_id", "lead_id", "id", name="uq_lead_contact_tenant_lead_id"),
        ForeignKeyConstraint(["tenant_id", "lead_id"], ["revenue_os_leads.tenant_id", "revenue_os_leads.id"], name="fk_lead_contact_tenant_lead"),
    )
    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id = mapped_column(String(64), nullable=False)
    lead_id = mapped_column(UUID(as_uuid=True), nullable=False)
    channel = mapped_column(String(50), nullable=False)
    address = mapped_column(String(320), nullable=False)
    consent = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    consent_source = mapped_column(Text, nullable=True)
    last_inbound_at = mapped_column(DateTime(timezone=True), nullable=True)
    is_friend = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    recipient_eligible = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class OutreachCampaign(Base):
    """Disabled-by-default tenant outreach sequence configuration."""

    __tablename__ = "revenue_os_outreach_campaigns"
    __table_args__ = (UniqueConstraint("tenant_id", "id", name="uq_outreach_campaign_tenant_id"),)
    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id = mapped_column(String(64), nullable=False)
    name = mapped_column(String(255), nullable=False)
    enabled = mapped_column(Boolean, nullable=False, default=False, server_default="false")
    language = mapped_column(String(16), nullable=False, default="en", server_default="en")
    sender = mapped_column(String(320), nullable=True)
    offer = mapped_column(Text, nullable=True)
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class OutreachMessage(Base):
    """Durable tenant delivery ledger; payload can be erased after retention."""

    __tablename__ = "revenue_os_outreach_messages"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_outreach_message_tenant_id"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_outreach_message_idempotency"),
        ForeignKeyConstraint(["tenant_id", "lead_id"], ["revenue_os_leads.tenant_id", "revenue_os_leads.id"], name="fk_outreach_message_tenant_lead"),
        ForeignKeyConstraint(["tenant_id", "lead_id", "contact_id"], ["revenue_os_lead_contacts.tenant_id", "revenue_os_lead_contacts.lead_id", "revenue_os_lead_contacts.id"], name="fk_outreach_message_tenant_contact"),
        ForeignKeyConstraint(["tenant_id", "connection_id"], ["revenue_os_provider_connections.tenant_id", "revenue_os_provider_connections.id"], name="fk_outreach_message_tenant_connection"),
        ForeignKeyConstraint(["tenant_id", "campaign_id"], ["revenue_os_outreach_campaigns.tenant_id", "revenue_os_outreach_campaigns.id"], name="fk_outreach_message_tenant_campaign"),
        CheckConstraint("direction IN ('out','in')", name="ck_outreach_message_direction"),
        CheckConstraint("status IN ('draft','review','approved','scheduled','processing','sent','received','failed','cancelled','suppressed','pending_approval','queued','sending','unknown','deferred','delivered','read')", name="ck_outreach_message_status"),
        CheckConstraint("attempt_count >= 0 AND sequence_step >= 0", name="ck_outreach_message_counts"),
        Index("ix_outreach_message_dispatch", "status", "scheduled_at", "claim_expires_at"),
        Index("ix_outreach_message_tenant_lead", "tenant_id", "lead_id"),
    )
    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id = mapped_column(String(64), nullable=False)
    lead_id = mapped_column(UUID(as_uuid=True), nullable=False)
    contact_id = mapped_column(UUID(as_uuid=True), nullable=False)
    connection_id = mapped_column(UUID(as_uuid=True), nullable=False)
    campaign_id = mapped_column(UUID(as_uuid=True), nullable=True)
    # Approval is a legacy unscoped table: services validate its approved object ownership.
    approval_id = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_approvals.id"), nullable=True)
    payload_ciphertext = mapped_column(LargeBinary, nullable=True)
    direction = mapped_column(String(3), nullable=False, default="out", server_default="out")
    status = mapped_column(String(24), nullable=False, default="draft", server_default="draft")
    idempotency_key = mapped_column(String(255), nullable=False)
    provider_message_id = mapped_column(String(255), nullable=True)
    provider_thread_id = mapped_column(String(255), nullable=True)
    sequence_step = mapped_column(Integer, nullable=False, default=0, server_default="0")
    scheduled_at = mapped_column(DateTime(timezone=True), nullable=True)
    sent_at = mapped_column(DateTime(timezone=True), nullable=True)
    received_at = mapped_column(DateTime(timezone=True), nullable=True)
    retention_until = mapped_column(DateTime(timezone=True), nullable=True)
    attempt_count = mapped_column(Integer, nullable=False, default=0, server_default="0")
    claim_expires_at = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason = mapped_column(Text, nullable=True)
    metadata_ = mapped_column("metadata", JSONB, nullable=False, default=dict, server_default="{}")


class OutreachSuppression(Base):
    """Hashed contact suppression retained without keeping the contact payload."""

    __tablename__ = "revenue_os_outreach_suppressions"
    __table_args__ = (UniqueConstraint("tenant_id", "channel", "address_hash", name="uq_outreach_suppression_address"),)
    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id = mapped_column(String(64), nullable=False)
    channel = mapped_column(String(50), nullable=False)
    address_hash = mapped_column(String(64), nullable=False)
    reason = mapped_column(Text, nullable=False)
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class Deal(Base):
    """Tenant-owned sales outcome with an optional merchant checkout URL."""

    __tablename__ = "revenue_os_deals"
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "lead_id"], ["revenue_os_leads.tenant_id", "revenue_os_leads.id"], name="fk_deal_tenant_lead"),
        CheckConstraint("amount_cents >= 0", name="ck_deal_amount_nonnegative"),
        CheckConstraint("status IN ('open','won','lost')", name="ck_deal_status"),
        Index("ix_deal_tenant_lead", "tenant_id", "lead_id"),
    )
    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id = mapped_column(String(64), nullable=False)
    lead_id = mapped_column(UUID(as_uuid=True), nullable=False)
    title = mapped_column(String(255), nullable=False)
    amount_cents = mapped_column(Integer, nullable=True)
    currency = mapped_column(String(3), nullable=False, default="THB", server_default="THB")
    checkout_url = mapped_column(String(2048), nullable=True)
    status = mapped_column(String(16), nullable=False, default="open", server_default="open")
    lost_reason = mapped_column(Text, nullable=True)
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())
    closed_at = mapped_column(DateTime(timezone=True), nullable=True)


class PublicationAttempt(Base):
    """Idempotent publication attempt with durable multi-step provider state."""

    __tablename__ = "revenue_os_publication_attempts"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_publication_attempt_idempotency"),
        ForeignKeyConstraint(["tenant_id", "connection_id"], ["revenue_os_provider_connections.tenant_id", "revenue_os_provider_connections.id"], name="fk_publication_attempt_tenant_connection"),
        CheckConstraint("status IN ('draft','review','approved','scheduled','processing','published','failed','cancelled','pending','unknown','deferred')", name="ck_publication_attempt_status"),
        Index("ix_publication_attempt_dispatch", "status", "scheduled_at"),
    )
    id = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id = mapped_column(String(64), nullable=False)
    connection_id = mapped_column(UUID(as_uuid=True), nullable=False)
    payload_ciphertext = mapped_column(LargeBinary, nullable=False)
    idempotency_key = mapped_column(String(255), nullable=False)
    status = mapped_column(String(24), nullable=False, default="draft", server_default="draft")
    provider_post_id = mapped_column(String(255), nullable=True)
    checkpoint = mapped_column(JSONB, nullable=False, default=dict, server_default="{}")
    scheduled_at = mapped_column(DateTime(timezone=True), nullable=True)
    created_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class LeadMagnet(Base):
    """
    Lead magnets (free offers)
    """
    __tablename__ = "revenue_os_lead_magnets"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_lead_magnets_slug"),
        CheckConstraint("opt_in_count >= 0", name="ck_lead_magnets_opt_in_count_non_negative"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False)

    target_product_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id"))
    promise: Mapped[Optional[str]] = mapped_column(Text)
    file_url: Mapped[Optional[str]] = mapped_column(String(500))
    landing_page_url: Mapped[Optional[str]] = mapped_column(String(500))

    status: Mapped[str] = mapped_column(String(50), default="draft")
    opt_in_count: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class LeadEvent(Base):
    """
    Lead activity tracking
    """
    __tablename__ = "revenue_os_lead_events"
    __table_args__ = (
        UniqueConstraint("event", "email", "event_id", name="uq_lead_event_public_id"),
        Index("ix_lead_events_lead_created", "lead_id", "created_at"),
        Index("ix_lead_events_email_event", "email", "event"),
        Index("ix_lead_events_event_id", "event_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    lead_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_leads.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    event: Mapped[str] = mapped_column(String(100), nullable=False)
    event_id: Mapped[Optional[str]] = mapped_column(String(255))

    source: Mapped[Optional[str]] = mapped_column(String(100))
    content_post_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_content_posts.id"))
    product_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id"))

    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RevenueCampaign(Base):
    """
    Revenue campaigns with budget tracking
    """
    __tablename__ = "revenue_os_campaigns"
    __table_args__ = (
        UniqueConstraint("slug", name="uq_revenue_campaign_slug"),
        Index("ix_campaign_status_product", "status", "product_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)  # Multi-tenant
    product_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id"))

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[CampaignStatus] = mapped_column(SAEnum(CampaignStatus), default=CampaignStatus.DRAFT)

    objective: Mapped[str] = mapped_column(String(100), default="lead_to_sale")
    target_audience: Mapped[Optional[str]] = mapped_column(Text)
    offer_angle: Mapped[Optional[str]] = mapped_column(Text)
    primary_cta: Mapped[Optional[str]] = mapped_column(Text)

    utm_source: Mapped[Optional[str]] = mapped_column(String(100))
    utm_medium: Mapped[Optional[str]] = mapped_column(String(100))
    utm_campaign: Mapped[Optional[str]] = mapped_column(String(150))

    budget_cents: Mapped[int] = mapped_column(Integer, default=0)
    spend_cents: Mapped[int] = mapped_column(Integer, default=0)
    target_revenue_cents: Mapped[int] = mapped_column(Integer, default=0)
    actual_revenue_cents: Mapped[int] = mapped_column(Integer, default=0)

    guardrails: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)
    metrics: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)
    paused_reason: Mapped[Optional[str]] = mapped_column(Text)

    start_date: Mapped[Optional[datetime]] = mapped_column(Date)
    end_date: Mapped[Optional[datetime]] = mapped_column(Date)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AttributionEvent(Base):
    """
    Attribution tracking for campaigns
    """
    __tablename__ = "revenue_os_attribution_events"
    __table_args__ = (
        UniqueConstraint("event_id", name="uq_attribution_event_id"),
        Index("ix_attribution_campaign_event", "campaign_id", "event_type"),
        Index("ix_attribution_source_created", "source", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_id: Mapped[Optional[str]] = mapped_column(String(255), default=lambda: str(uuid4()))
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)

    campaign_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_campaigns.id"))
    product_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id"))
    content_post_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_content_posts.id"))
    lead_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_leads.id"))
    customer_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_customers.id"))
    order_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"))

    source: Mapped[Optional[str]] = mapped_column(String(100))
    medium: Mapped[Optional[str]] = mapped_column(String(100))
    campaign: Mapped[Optional[str]] = mapped_column(String(150))

    value_cents: Mapped[int] = mapped_column(Integer, default=0)
    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class RevenueExperiment(Base):
    """
    A/B testing experiments
    """
    __tablename__ = "revenue_os_experiments"
    __table_args__ = (
        Index("ix_experiment_campaign_status", "campaign_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    campaign_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_campaigns.id"))
    product_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id"))

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    hypothesis: Mapped[str] = mapped_column(Text, nullable=False)

    variant_a: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)
    variant_b: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)

    success_metric: Mapped[str] = mapped_column(String(100), default="paid_conversion_rate")
    status: Mapped[str] = mapped_column(String(50), default="draft")
    result: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)

    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())



# ══════════════════════════════════════════════════════════════════
# CONTENT & APPROVAL MODELS
# ══════════════════════════════════════════════════════════════════

class ContentIdea(Base):
    """
    Content ideas for marketing
    """
    __tablename__ = "revenue_os_content_ideas"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    topic: Mapped[str] = mapped_column(String(255), nullable=False)
    platform: Mapped[str] = mapped_column(String(50), default="tiktok")

    hook: Mapped[Optional[str]] = mapped_column(Text)
    angle: Mapped[Optional[str]] = mapped_column(Text)

    target_product_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id"))
    score: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[ContentStatus] = mapped_column(SAEnum(ContentStatus), default=ContentStatus.IDEA)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ContentPost(Base):
    """
    Published content posts
    """
    __tablename__ = "revenue_os_content_posts"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    content_idea_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_content_ideas.id"))

    platform: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(255))
    script: Mapped[Optional[str]] = mapped_column(Text)
    caption: Mapped[Optional[str]] = mapped_column(Text)
    cta: Mapped[Optional[str]] = mapped_column(Text)
    hashtags: Mapped[Optional[str]] = mapped_column(Text)

    status: Mapped[str] = mapped_column(String(50), default="draft")
    post_url: Mapped[Optional[str]] = mapped_column(String(500))

    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    clicks: Mapped[int] = mapped_column(Integer, default=0)
    leads: Mapped[int] = mapped_column(Integer, default=0)
    sales: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    posted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class Approval(Base):
    """
    Human approval workflow
    """
    __tablename__ = "revenue_os_approvals"
    __table_args__ = (
        Index("ix_approvals_status", "status"),
        Index("ix_approvals_item_type_id", "object_type", "object_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    object_type: Mapped[str] = mapped_column(String(100), nullable=False)
    object_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), nullable=False)

    product_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id", ondelete="SET NULL"))
    content_post_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_content_posts.id", ondelete="SET NULL"))
    # Keep the mutually-referencing approval/draft FKs as named ALTER
    # constraints so SQLAlchemy can create and drop the metadata without an
    # unresolvable table-order cycle.  The names match the baseline migration.
    ai_draft_id: Mapped[Optional[UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "revenue_os_ai_drafts.id",
            ondelete="SET NULL",
            name="fk_baseline_approvals_ai_draft_id",
            use_alter=True,
        ),
    )

    title: Mapped[Optional[str]] = mapped_column(String(255))
    preview: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[ApprovalStatus] = mapped_column(SAEnum(ApprovalStatus), default=ApprovalStatus.PENDING)

    requested_by_agent: Mapped[Optional[str]] = mapped_column(String(100))
    ceo_notes: Mapped[Optional[str]] = mapped_column(Text)
    reason: Mapped[Optional[str]] = mapped_column(Text)

    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AIDraft(Base):
    """
    AI-generated drafts
    """
    __tablename__ = "revenue_os_ai_drafts"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    draft_type: Mapped[str] = mapped_column(String(100), nullable=False)

    object_type: Mapped[Optional[str]] = mapped_column(String(100))
    object_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True))

    lead_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_leads.id"))
    campaign_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_campaigns.id"))

    prompt: Mapped[Optional[str]] = mapped_column(Text)
    output: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[Optional[str]] = mapped_column(String(998))

    model_used: Mapped[Optional[str]] = mapped_column(String(100))
    anthropic_model: Mapped[Optional[str]] = mapped_column(String(100))
    prompt_tokens: Mapped[Optional[int]] = mapped_column(Integer)
    completion_tokens: Mapped[Optional[int]] = mapped_column(Integer)

    approval_id: Mapped[Optional[UUID]] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "revenue_os_approvals.id",
            ondelete="SET NULL",
            name="fk_baseline_ai_drafts_approval_id",
            use_alter=True,
        ),
    )
    approval_status: Mapped[str] = mapped_column(String(50), default="pending_approval")

    generated_by_agent: Mapped[Optional[str]] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ══════════════════════════════════════════════════════════════════
# EMAIL & DELIVERY MODELS
# ══════════════════════════════════════════════════════════════════

class EmailOutbox(Base):
    """
    Email queue with retry logic
    """
    __tablename__ = "revenue_os_email_outbox"
    __table_args__ = (
        Index("ix_email_outbox_status", "status"),
        UniqueConstraint("email_key", name="uq_email_outbox_email_key"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"))
    customer_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_customers.id"))

    email_key: Mapped[Optional[str]] = mapped_column(String(255))
    to_email: Mapped[str] = mapped_column(String(255), nullable=False)
    to_name: Mapped[Optional[str]] = mapped_column(String(255))

    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    html_body: Mapped[Optional[str]] = mapped_column(Text)
    text_body: Mapped[Optional[str]] = mapped_column(Text)

    from_email: Mapped[Optional[str]] = mapped_column(String(320))
    reply_to: Mapped[Optional[str]] = mapped_column(String(320))

    approval_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_approvals.id"))
    status: Mapped[EmailStatus] = mapped_column(SAEnum(EmailStatus), default=EmailStatus.PENDING)

    scheduled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    resend_message_id: Mapped[Optional[str]] = mapped_column(String(255))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DeliveryEvent(Base):
    """
    Product delivery tracking
    """
    __tablename__ = "revenue_os_delivery_events"
    __table_args__ = (
        Index("ix_delivery_order_type", "order_id", "event_type"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"), nullable=False)
    customer_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_customers.id"))

    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    delivery_type: Mapped[Optional[str]] = mapped_column(String(100))
    channel: Mapped[str] = mapped_column(String(50), default="delivery_page")
    status: Mapped[DeliveryStatus] = mapped_column(SAEnum(DeliveryStatus), default=DeliveryStatus.QUEUED)

    email_outbox_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_email_outbox.id"))
    message: Mapped[Optional[str]] = mapped_column(Text)

    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    failed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[Optional[str]] = mapped_column(Text)

    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())



# ══════════════════════════════════════════════════════════════════
# AUTOMATION & INCIDENT MODELS
# ══════════════════════════════════════════════════════════════════

class AutomationLock(Base):
    """
    Distributed locks for Celery tasks
    """
    __tablename__ = "revenue_os_automation_locks"
    __table_args__ = (
        Index("ix_locks_expires_at", "locked_until"),
    )

    name: Mapped[str] = mapped_column(String(100), primary_key=True)
    owner: Mapped[str] = mapped_column(String(100), nullable=False)
    locked_by_worker: Mapped[Optional[str]] = mapped_column(String(255))

    locked_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    heartbeat_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AutomationRun(Base):
    """
    Automation execution logs
    """
    __tablename__ = "revenue_os_automation_runs"
    __table_args__ = (
        Index("ix_automation_run_type_status", "run_type", "status"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    run_type: Mapped[str] = mapped_column(String(100), nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="running")

    summary: Mapped[Optional[str]] = mapped_column(Text)
    metrics: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)
    error: Mapped[Optional[str]] = mapped_column(Text)

    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


class IncidentEvent(Base):
    """
    System incidents and alerts
    """
    __tablename__ = "revenue_os_incident_events"
    __table_args__ = (
        Index("ix_incidents_severity", "severity"),
        Index("ix_incidents_created_at", "created_at"),
        Index("ix_incident_status_severity", "status", "severity"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    severity: Mapped[IncidentSeverity] = mapped_column(SAEnum(IncidentSeverity), default=IncidentSeverity.LOW)
    status: Mapped[str] = mapped_column(String(50), default="open")  # open, mitigated, resolved

    source_agent: Mapped[Optional[str]] = mapped_column(String(100))
    source: Mapped[Optional[str]] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    message: Mapped[Optional[str]] = mapped_column(Text)

    affected_campaign_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_campaigns.id"))
    affected_order_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"))

    bwcp_message_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True))
    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)

    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    resolution_notes: Mapped[Optional[str]] = mapped_column(Text)
    notified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WebhookEvent(Base):
    """
    Webhook event log (Stripe, Gumroad, etc.)
    """
    __tablename__ = "revenue_os_webhook_events"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", name="uq_webhook_provider_event"),
        UniqueConstraint("platform", "platform_event_id", name="uq_webhook_platform_event"),
        Index("ix_webhook_events_processed", "processed"),
        Index("ix_webhook_events_platform_event", "platform", "event_type"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    platform: Mapped[Optional[str]] = mapped_column(String(50))
    platform_event_id: Mapped[Optional[str]] = mapped_column(String(255))

    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    event_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[Optional[str]] = mapped_column(String(255))

    status: Mapped[str] = mapped_column(String(50), default="received")
    processed: Mapped[bool] = mapped_column(Boolean, default=False)

    payload: Mapped[Optional[dict]] = mapped_column(JSONB)
    processing_error: Mapped[Optional[str]] = mapped_column(Text)
    retry_count: Mapped[int] = mapped_column(Integer, default=0)

    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ══════════════════════════════════════════════════════════════════
# METRICS & ANALYTICS MODELS
# ══════════════════════════════════════════════════════════════════

class MetricDaily(Base):
    """
    Daily aggregated metrics
    """
    __tablename__ = "revenue_os_metrics_daily"
    __table_args__ = (
        UniqueConstraint("date", name="uq_metrics_daily_date"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    date: Mapped[datetime] = mapped_column(Date, nullable=False)

    visits: Mapped[int] = mapped_column(Integer, default=0)
    leads: Mapped[int] = mapped_column(Integer, default=0)
    sales: Mapped[int] = mapped_column(Integer, default=0)
    revenue_cents: Mapped[int] = mapped_column(Integer, default=0)

    content_published: Mapped[int] = mapped_column(Integer, default=0)
    email_sent: Mapped[int] = mapped_column(Integer, default=0)
    service_inquiries: Mapped[int] = mapped_column(Integer, default=0)

    conversion_rate: Mapped[float] = mapped_column(Float, default=0.0)
    notes: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class StrategyLog(Base):
    """
    Weekly strategy reviews
    """
    __tablename__ = "revenue_os_strategy_logs"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    week_start: Mapped[datetime] = mapped_column(Date, nullable=False)

    summary: Mapped[Optional[str]] = mapped_column(Text)
    what_worked: Mapped[Optional[str]] = mapped_column(Text)
    what_failed: Mapped[Optional[str]] = mapped_column(Text)
    recommendations: Mapped[Optional[str]] = mapped_column(Text)
    top_3_actions: Mapped[Optional[str]] = mapped_column(Text)
    kill_list: Mapped[Optional[str]] = mapped_column(Text)
    double_down_list: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditLog(Base):
    """
    System audit trail. Append-only; tamper-evident via SHA-256 hash chain.

    Spec L252-253: "Tamper evidence uses a SHA-256 hash chain over canonical
    event bytes plus the previous event hash. Periodic signed export is the
    recovery/archive boundary." The chain is computed by a SQLAlchemy
    before_insert event listener in services/sea/audit_chain.py (Phase 0).

    prev_hash: SHA-256 hex of the previous event_hash; "" (empty string) for
    the very first event in a tenant's chain.
    event_hash: SHA-256 hex of canonical_json(event) + prev_hash.
    """
    __tablename__ = "revenue_os_audit_logs"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)

    object_type: Mapped[Optional[str]] = mapped_column(String(100))
    object_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True))

    message: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    # ── SHA-256 hash chain (spec L252-253, HR_04) ──
    prev_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")
    event_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="", server_default="")

    __table_args__ = (
        Index("ix_audit_logs_event_type", "event_type"),
        Index("ix_audit_logs_created_at", "created_at"),
    )


class ServiceOffer(Base):
    """
    Service offerings
    """
    __tablename__ = "revenue_os_service_offers"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(255), nullable=False)

    price_min_cents: Mapped[Optional[int]] = mapped_column(Integer)
    price_max_cents: Mapped[Optional[int]] = mapped_column(Integer)

    promise: Mapped[Optional[str]] = mapped_column(Text)
    deliverables: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50), default="active")

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class Task(Base):
    """
    Task management
    """
    __tablename__ = "revenue_os_tasks"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)

    priority: Mapped[int] = mapped_column(Integer, default=50)
    category: Mapped[Optional[str]] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(50), default="pending")

    due_date: Mapped[Optional[datetime]] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# ══════════════════════════════════════════════════════════════════
# TRANSACTIONAL OUTBOX (HR-07: Guaranteed Delivery)
# ══════════════════════════════════════════════════════════════════

class OutboxEvent(Base):
    """
    Transactional Outbox for guaranteed event delivery.
    Events are written in same DB transaction as business changes,
    then picked up by Celery workers for reliable delivery.
    """
    __tablename__ = "outbox_events"
    __table_args__ = (
        Index("ix_outbox_processed_at", "processed_at"),
        Index("ix_outbox_aggregate", "aggregate_type", "aggregate_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    aggregate_type: Mapped[str] = mapped_column(String(100), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(255), nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    headers: Mapped[Optional[dict]] = mapped_column(JSONB)
    correlation_id: Mapped[Optional[str]] = mapped_column(String(255))
    causation_id: Mapped[Optional[str]] = mapped_column(String(255))

    processed: Mapped[bool] = mapped_column(Boolean, default=False)
    processed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[Optional[str]] = mapped_column(Text)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ══════════════════════════════════════════════════════════════════
# AGENT MESSAGING (BWCP)
# ══════════════════════════════════════════════════════════════════

class BWCPMessage(Base):
    """
    Belief-Will-Can-Plan messages for agent choreography.
    Enables async communication between Visionary, Sales, and ChiefOfStaff agents.
    """
    __tablename__ = "bwcp_messages"
    __table_args__ = (
        Index("ix_bwcp_conversation", "conversation_id", "created_at"),
        Index("ix_bwcp_sender_type", "sender_agent", "message_type"),
        Index("ix_bwcp_delivered", "delivered"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    conversation_id: Mapped[str] = mapped_column(String(255), nullable=False)

    sender_agent: Mapped[AgentType] = mapped_column(SAEnum(AgentType), nullable=False)
    recipient_agent: Mapped[AgentType] = mapped_column(SAEnum(AgentType), nullable=False)
    message_type: Mapped[BWCPMessageType] = mapped_column(SAEnum(BWCPMessageType), nullable=False)

    # BWCP Structure
    belief: Mapped[Optional[str]] = mapped_column(Text)
    will: Mapped[Optional[str]] = mapped_column(Text)
    can: Mapped[Optional[dict]] = mapped_column(JSONB)
    plan: Mapped[Optional[dict]] = mapped_column(JSONB)

    # Related entities
    campaign_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_campaigns.id"))
    lead_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_leads.id"))
    approval_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_approvals.id"))
    incident_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_incident_events.id"))

    # Delivery tracking
    delivered: Mapped[bool] = mapped_column(Boolean, default=False)
    delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ══════════════════════════════════════════════════════════════════
# LEAD SCORING HISTORY
# ══════════════════════════════════════════════════════════════════

class LeadScoreHistory(Base):
    """
    Immutable history of lead score calculations.
    Tracks what factors contributed to score changes.
    """
    __tablename__ = "lead_score_history"
    __table_args__ = (
        Index("ix_lead_score_history_lead_id", "lead_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    lead_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_leads.id"), nullable=False)

    score: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_score: Mapped[Optional[int]] = mapped_column(Integer)
    delta: Mapped[int] = mapped_column(Integer, nullable=False)

    # Scoring factors
    email_domain_score: Mapped[int] = mapped_column(Integer, default=0)
    source_score: Mapped[int] = mapped_column(Integer, default=0)
    behavior_score: Mapped[int] = mapped_column(Integer, default=0)
    recency_score: Mapped[int] = mapped_column(Integer, default=0)

    # AI analysis
    ai_rationale: Mapped[Optional[str]] = mapped_column(Text)
    ai_model: Mapped[Optional[str]] = mapped_column(String(100))

    # Trigger context
    triggered_by: Mapped[str] = mapped_column(String(100), nullable=False)
    campaign_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_campaigns.id"))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ══════════════════════════════════════════════════════════════════
# PROMPT VERSIONING
# ══════════════════════════════════════════════════════════════════

class PromptVersion(Base):
    """
    Versioned prompt templates for reproducible AI interactions.
    Enables rollback and comparison of prompt effectiveness.
    """
    __tablename__ = "prompt_versions"
    __table_args__ = (
        Index("ix_prompt_version", "prompt_key", "version", unique=True),
        Index("ix_prompt_active", "prompt_key", "is_active"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)

    prompt_key: Mapped[str] = mapped_column(String(100), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)

    # Content
    system_prompt: Mapped[str] = mapped_column(Text, nullable=False)
    user_template: Mapped[Optional[str]] = mapped_column(Text)
    example_few_shot: Mapped[Optional[list]] = mapped_column(JSONB)

    # Configuration
    model_config: Mapped[dict] = mapped_column(JSONB, default=dict)
    expected_output_schema: Mapped[Optional[dict]] = mapped_column(JSONB)

    # Metadata
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    deprecated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Performance tracking
    total_calls: Mapped[int] = mapped_column(Integer, default=0)
    avg_latency_ms: Mapped[float] = mapped_column(Float, default=0.0)
    success_rate: Mapped[float] = mapped_column(Float, default=1.0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# ══════════════════════════════════════════════════════════════════
# CAMPAIGN BUDGET SNAPSHOT
# ══════════════════════════════════════════════════════════════════

class CampaignBudgetSnapshot(Base):
    """
    Daily snapshots of campaign budget state for analytics.
    Enables budget trend analysis and alerts.
    """
    __tablename__ = "campaign_budget_snapshots"
    __table_args__ = (
        Index("ix_campaign_snapshot_date", "campaign_id", "snapshot_date", unique=True),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)

    campaign_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_campaigns.id"), nullable=False)
    snapshot_date: Mapped[datetime] = mapped_column(Date, nullable=False)

    # Budget state
    budget_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    spent_cents: Mapped[int] = mapped_column(Integer, default=0)
    remaining_cents: Mapped[int] = mapped_column(Integer, nullable=False)

    # Derived metrics
    spend_percentage: Mapped[float] = mapped_column(Float, default=0.0)
    days_remaining: Mapped[int] = mapped_column(Integer, default=0)
    projected_overrun: Mapped[bool] = mapped_column(Boolean, default=False)

    # Attribution
    attributed_revenue_cents: Mapped[int] = mapped_column(Integer, default=0)
    roas: Mapped[float] = mapped_column(Float, default=0.0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ══════════════════════════════════════════════════════════════════
# ATTRIBUTION SUMMARY
# ══════════════════════════════════════════════════════════════════

class AttributionSummary(Base):
    """
    Pre-computed attribution summaries for fast dashboard queries.
    Aggregates AttributionEvent data for reporting.
    """
    __tablename__ = "attribution_summaries"
    __table_args__ = (
        Index("ix_attribution_period", "period_type", "period_start"),
        Index("ix_attribution_campaign", "campaign_id", "period_start"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)

    period_type: Mapped[str] = mapped_column(String(20), nullable=False)  # day, week, month
    period_start: Mapped[datetime] = mapped_column(Date, nullable=False)
    period_end: Mapped[datetime] = mapped_column(Date, nullable=False)

    campaign_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_campaigns.id"))
    lead_id: Mapped[Optional[UUID]] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_leads.id"))

    # Attribution metrics
    touchpoints: Mapped[int] = mapped_column(Integer, default=0)
    first_touch_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    last_touch_date: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    # Conversion tracking
    converted: Mapped[bool] = mapped_column(Boolean, default=False)
    converted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    conversion_value_cents: Mapped[int] = mapped_column(Integer, default=0)
    attributed_revenue_cents: Mapped[int] = mapped_column(Integer, default=0)

    # Channel breakdown
    channel_breakdown: Mapped[dict] = mapped_column(JSONB, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# ══════════════════════════════════════════════════════════════════
# POLICY & AUTONOMY MODELS
# ══════════════════════════════════════════════════════════════════

class PolicyRule(Base):
    """Policy engine rules - the ONLY automated guardrail on top of the staged
    autonomy rollout (Task 12). Agents cannot modify these (authenticated admin API,
    Task 1a). A money-moving action is expected to have BOTH a PERCENT rule and an
    ABSOLUTE rule; PolicyEngine.check() denies if either is exceeded."""
    __tablename__ = "revenue_os_policy_rules"
    __table_args__ = (
        Index("ix_policy_action_scope", "action", "scope"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    action: Mapped[str] = mapped_column(String(50), nullable=False)
    rule_type: Mapped[RuleType] = mapped_column(SAEnum(RuleType), nullable=False)
    value: Mapped[Optional[float]] = mapped_column(Float)
    value_type: Mapped[ValueType] = mapped_column(SAEnum(ValueType), default=ValueType.PERCENT, nullable=False)
    limited_multiplier: Mapped[float] = mapped_column(Float, default=0.25, nullable=False)
    scope: Mapped[str] = mapped_column(String(50), default="global")
    scope_value: Mapped[Optional[str]] = mapped_column(String(255))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    description: Mapped[Optional[str]] = mapped_column(String(500))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AutonomyState(Base):
    """Global autonomy state (singleton row, id=1). Holds a MODE, not a boolean —
    a freshly-migrated row must default to OFF, never full autonomy (Risk Audit #1).
    Task 12 is the only place expected to advance this past OFF, after its stage gates."""
    __tablename__ = "revenue_os_autonomy_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    mode: Mapped[AutonomyMode] = mapped_column(SAEnum(AutonomyMode), default=AutonomyMode.OFF, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SupportVerification(Base):
    """One-time codes proving email ownership before WISMO/refund actions (Risk Audit #3/#7)."""
    __tablename__ = "revenue_os_support_verifications"
    __table_args__ = (
        Index("ix_support_verification_email", "email"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# ══════════════════════════════════════════════════════════════════
# CHANNEL / SUPPLIER / ADS / PRICING MODELS (Phase 2)
# ══════════════════════════════════════════════════════════════════

class ChannelConnection(Base):
    """A connected external commerce channel (Shopify, POD supplier...).
    config stores NON-secret settings only; credentials live in env/secrets."""
    __tablename__ = "revenue_os_channel_connections"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    channel: Mapped[ChannelType] = mapped_column(SAEnum(ChannelType), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    config: Mapped[dict] = mapped_column(JSONB, default=dict)
    last_sync_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SupplierOrder(Base):
    """External POD/dropship order tracking. idempotency_key prevents double submission."""
    __tablename__ = "revenue_os_supplier_orders"
    __table_args__ = (
        UniqueConstraint("idempotency_key", name="uq_supplier_orders_idempotency_key"),
        Index("ix_supplier_orders_order_id", "order_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    order_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"), nullable=False)
    supplier: Mapped[str] = mapped_column(String(100), nullable=False)
    supplier_order_ref: Mapped[Optional[str]] = mapped_column(String(255))
    idempotency_key: Mapped[str] = mapped_column(String(255), nullable=False)
    status: Mapped[SupplierStatus] = mapped_column(SAEnum(SupplierStatus), default=SupplierStatus.SUBMITTED, nullable=False)
    tracking_number: Mapped[Optional[str]] = mapped_column(String(255))
    raw: Mapped[Optional[dict]] = mapped_column(JSONB, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AdCampaignSync(Base):
    """Mirror of an external ad campaign (budget/spend/roas). Budgets are only
    changed by the policy-gated ads agent job."""
    __tablename__ = "revenue_os_ad_campaign_syncs"
    __table_args__ = (
        UniqueConstraint("platform", "platform_campaign_id", name="uq_ad_campaign_platform_id"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    platform: Mapped[str] = mapped_column(String(50), nullable=False)
    platform_campaign_id: Mapped[str] = mapped_column(String(255), nullable=False)
    name: Mapped[Optional[str]] = mapped_column(String(255))
    status: Mapped[Optional[str]] = mapped_column(String(50))
    daily_budget_cents: Mapped[int] = mapped_column(Integer, default=0)
    spend_cents: Mapped[int] = mapped_column(Integer, default=0)
    revenue_cents: Mapped[int] = mapped_column(Integer, default=0)
    roas: Mapped[float] = mapped_column(Float, default=0.0)
    last_synced_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    metadata_: Mapped[Optional[dict]] = mapped_column("metadata", JSONB, default=dict)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class PriceChangeLock(Base):
    """Per-product rate-limit for price changes (shared price-write path, Task 6)."""
    __tablename__ = "revenue_os_price_change_locks"

    product_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    last_change_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_delta_percent: Mapped[float] = mapped_column(Float, default=0.0)

# ══════════════════════════════════════════════════════════════════
# AFFILIATE / INVENTORY MODELS (Phase 3)
# ══════════════════════════════════════════════════════════════════

class Affiliate(Base):
    """Affiliate/KOL program member. Commission is policy-capped (AFFILIATE rules)."""
    __tablename__ = "revenue_os_affiliates"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    code: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)
    commission_percent: Mapped[float] = mapped_column(Float, default=0.0)
    status: Mapped[AffiliateStatus] = mapped_column(SAEnum(AffiliateStatus), default=AffiliateStatus.ACTIVE, nullable=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AffiliatePayout(Base):
    """Commission payout for a confirmed attributed sale."""
    __tablename__ = "revenue_os_affiliate_payouts"
    __table_args__ = (
        Index("ix_affiliate_payouts_status", "status"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    affiliate_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_affiliates.id"), nullable=False)
    order_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_orders.id"), nullable=False)
    amount_cents: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending")  # pending|approved|paid|rejected
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ChannelInventory(Base):
    """Per-channel stock mirror with a safety buffer (never oversell).
    listing_id holds the channel-side item/product id returned by listing
    sync (used to switch add_item -> update_item on re-push)."""
    __tablename__ = "revenue_os_channel_inventory"

    channel: Mapped[ChannelType] = mapped_column(SAEnum(ChannelType), primary_key=True)
    product_id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("revenue_os_products.id"), primary_key=True)
    channel_stock: Mapped[int] = mapped_column(Integer, default=0)
    stock_buffer: Mapped[int] = mapped_column(Integer, default=0)
    listing_id: Mapped[Optional[str]] = mapped_column(String(255))

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# ══════════════════════════════════════════════════════════════════
# OAUTH2 STORES (RFC 6749 / 7636 / 7662 / 7009)
# ══════════════════════════════════════════════════════════════════


class OAuthClient(Base):
    """Registered OAuth2 client applications.

    Persists client registrations across server restarts.
    client_secret is stored as a bcrypt hash — shown once at registration.
    """
    __tablename__ = "revenue_os_oauth_clients"
    __table_args__ = (
        Index("ix_oauth_clients_active", "is_active"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    client_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    client_name: Mapped[str] = mapped_column(String(255), nullable=False)
    client_secret_hash: Mapped[Optional[str]] = mapped_column(String(255))
    redirect_uris: Mapped[Optional[dict]] = mapped_column(JSONB, default=list)
    scopes: Mapped[Optional[dict]] = mapped_column(JSONB, default=list)
    is_confidential: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OAuthTokenRevocation(Base):
    """Revoked token JTIs (RFC 7009).

    Persists across server restarts so revoked tokens stay revoked.
    Old entries can be cleaned up after the token's natural expiry.
    """
    __tablename__ = "revenue_os_oauth_token_revocations"
    __table_args__ = (
        Index("ix_oauth_revocations_jti", "jti"),
        Index("ix_oauth_revocations_expires_at", "expires_at"),
    )

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    jti: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    token_type: Mapped[str] = mapped_column(String(20), nullable=False)  # access | refresh
    user_id: Mapped[Optional[str]] = mapped_column(String(64))
    revoked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))


# ══════════════════════════════════════════════════════════════════
# GRAXIA SEA PROOF-TO-PROFIT MODELS (Phase 0 — added 2026-08-30)
# Spec: docs/superpowers/specs/2026-08-30-graxia-sea-proof-to-profit-design.md
# Plan: docs/superpowers/plans/2026-08-30-graxia-sea-proof-to-profit-implementation.md
# All tables use __tablename__ = revenue_os_* to match repo convention.
# All timestamps are DateTime(timezone=True) (HR_25).
# All financial events route through audit/ledger path (HR_10).
# Append-only semantics enforced at service layer + hash chain on AuditLog.


class StageGate(Base):
    """Persisted StageGate record — the gate, not an env var (spec L186-189).

    Required to promote from one stage to the next. API, service, worker, CI
    script, and deployment entrypoint all check this table. Stage promotion is
    impossible without an active record here.
    """
    __tablename__ = "revenue_os_stage_gates"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    stage: Mapped[int] = mapped_column(Integer, nullable=False)  # 0..4 (StageNumber enum)
    build_id: Mapped[str] = mapped_column(String(64), nullable=False)
    approver_roles: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    scope_allowlist: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    revoked_reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        Index("ix_stage_gates_stage_active", "stage", "is_active"),
        Index("ix_stage_gates_expires_at", "expires_at"),
        CheckConstraint("stage >= 0 AND stage <= 4", name="ck_stage_gates_range"),
    )


class PiiWorkflowRegistry(Base):
    """PII quarantine requires a registered workflow first (spec L229-239)."""
    __tablename__ = "revenue_os_pii_workflow_registry"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    workflow_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    legal_basis: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    approver_graxia_operator: Mapped[str] = mapped_column(String(64), nullable=False)
    approver_compliance_reviewer: Mapped[str] = mapped_column(String(64), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('active','expired','revoked')", name="ck_pii_wf_status"),
        Index("ix_pii_wf_workflow_id", "workflow_id"),
        Index("ix_pii_wf_expires_at", "expires_at"),
    )


class PiiQuarantine(Base):
    """Encrypted PII quarantine row (spec L229-239, HR_15).

    ciphertext: per-record AES-GCM; data_key_wrapped: data key wrapped by the
    master key from the deployment secret manager. No plaintext PII ever lands
    in this table. retention_until caps at 30 days; default 14.
    """
    __tablename__ = "revenue_os_pii_quarantine"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    workflow_id: Mapped[str] = mapped_column(String(64), nullable=False)
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    data_key_wrapped: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    nonce: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    aad: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    retention_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    purged_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_pii_q_workflow", "workflow_id"),
        Index("ix_pii_q_retention_until", "retention_until"),
    )


class HypothesisLedger(Base):
    """HypothesisRecord in Pydantic terms (spec L221-222, L375-376)."""
    __tablename__ = "revenue_os_hypotheses"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    claim: Mapped[str] = mapped_column(Text, nullable=False)
    prior: Mapped[Numeric] = mapped_column(Numeric(20, 8), nullable=False)
    test: Mapped[str] = mapped_column(Text, nullable=False)
    metric_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    pass_threshold: Mapped[Numeric] = mapped_column(Numeric(20, 8), nullable=False)
    owner: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="open", nullable=False)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    closed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    evidence_refs: Mapped[list] = mapped_column(JSONB, default=list)

    __table_args__ = (
        CheckConstraint("status IN ('open','pass','fail','revise')", name="ck_hypothesis_status"),
        Index("ix_hypothesis_status", "status"),
        Index("ix_hypothesis_owner", "owner"),
    )


class ImportBatch(Base):
    """Tracks an import batch with its idempotency key.

    HR_03: same content + same key = return original; different content + same
    key = reject with idempotency_collision. The key formula matches spec L225.
    """
    __tablename__ = "revenue_os_import_batches"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    idempotency_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source_system: Mapped[str] = mapped_column(String(64), nullable=False)
    source_dataset: Mapped[str] = mapped_column(String(64), nullable=False)
    external_batch_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source_checksum: Mapped[str] = mapped_column(String(128), nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    rejected_reason: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','completed','rejected_collision','rejected_validation')",
            name="ck_import_batch_status",
        ),
        Index("ix_import_batch_tenant", "tenant_id"),
    )


class FxRate(Base):
    """Pinned FX rate row; fx_observed_at UTC (HR_25)."""
    __tablename__ = "revenue_os_fx_rates"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    from_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    to_currency: Mapped[str] = mapped_column(String(3), nullable=False)
    rate: Mapped[Numeric] = mapped_column(Numeric(20, 10), nullable=False)
    fx_source: Mapped[str] = mapped_column(String(64), nullable=False)
    fx_observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    pinned: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        UniqueConstraint("from_currency", "to_currency", "fx_observed_at", name="uq_fx_rate_obs"),
        Index("ix_fx_rate_pair", "from_currency", "to_currency"),
    )


class WriteApproval(Base):
    """Two-person approval nonce (spec L275-278).

    The agency write flow is:
      1. tenant_owner POSTs /api/sea/writes/preflight with action + payload
         + approver_1 + approver_2. Service validates the two-person rule,
         persists a WriteApproval row (24h expiry), returns the
         approval_id.
      2. tenant_owner POSTs /api/sea/writes/execute with the approval_id.
         Service atomically consumes the approval (sets consumed_at) +
         emits the audit event.
      3. The actual write (e.g. Shopify product_price_draft) fires. In
         Phase 4 the write is mocked (returns ok); Phase 5+ calls the
         real adapter.

    Why a separate table (vs an in-memory nonce store):
      - The nonce must survive worker / API process restarts
      - Concurrency: a single approval_id must be consumed exactly once
        (consumed_at is the atomic guard)
      - Audit: consumed_at + consumed_by leave a complete trail
    """
    __tablename__ = "revenue_os_write_approvals"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    approval_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    requester: Mapped[str] = mapped_column(String(64), nullable=False)
    approver_1: Mapped[str] = mapped_column(String(64), nullable=False)
    approver_2: Mapped[str] = mapped_column(String(64), nullable=False)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    consumed_by_action: Mapped[Optional[str]] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "status IN ('active','consumed','expired','revoked')",
            name="ck_write_approval_status",
        ),
        Index("ix_write_approval_tenant", "tenant_id"),
        Index("ix_write_approval_expires_at", "expires_at"),
    )


class WriteRequest(Base):
    """A write action that was executed (or attempted) under an approval.

    One approval_id may correspond to at most one WriteRequest
    (executed) or one WriteRequest with status='rejected' (rejected
    before execute). The request captures the resulting state of the
    write for audit + replay.
    """
    __tablename__ = "revenue_os_write_requests"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    approval_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    tenant_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    result: Mapped[Optional[dict]] = mapped_column(JSONB)
    rejected_reason: Mapped[Optional[str]] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    requester: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','uploading','executed','rejected','failed')",
            name="ck_write_request_status",
        ),
        Index("ix_write_request_tenant", "tenant_id"),
        Index("ix_write_request_status", "status"),
    )


class TenantMembership(Base):
    """Phase 7+: tenant ownership lookup table.

    The spec (L237-239) requires that tenant ownership be resolved
    server-side from a membership table, NOT from a JWT claim or a
    client header. This table is the source of truth: a row with
    role='tenant_owner' identifies the user that owns the tenant.

    The auth_service.get_tenant_owner_email(tenant_id) function
    queries this table and returns the owner's email. If no
    tenant_owner membership exists, the function returns None and
    the caller (e.g. payout_recon._notify_vat_warning) falls back
    to a placeholder email.

    HR-04 (ledger append-only): the membership table is mutable
    (it's a CRUD table, not a ledger). Every create/update/delete
    MUST emit an audit log entry via services.audit_helpers.
    """
    __tablename__ = "revenue_os_tenant_memberships"

    id: Mapped[UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid4)
    tenant_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    role: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=datetime.utcnow,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=datetime.utcnow,
    )

    __table_args__ = (
        UniqueConstraint(
            "tenant_id", "user_id",
            name="uq_revenue_os_tenant_memberships_tenant_user",
        ),
        Index("ix_revenue_os_tenant_memberships_tenant_id", "tenant_id"),
    )
