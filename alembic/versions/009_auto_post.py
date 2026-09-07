"""Tenant lead and outreach data foundation.

Revision ID: 009_auto_post
Revises: 008_user_accounts

Legacy leads remain in __legacy_unassigned__; public tenant APIs must reject
that sentinel. Case-fold email collisions stop the migration for explicit
operator reconciliation, without deleting or silently merging lead records.

Forward-only: restoring global email uniqueness would discard valid tenant or
DM-only leads. Rollback requires restoring a verified pre-migration backup.
All DDL below is frozen; runtime models must never be imported here.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "009_auto_post"
down_revision = "008_user_accounts"
branch_labels = None
depends_on = None


TABLE_SQL = (
    """
CREATE TABLE revenue_os_provider_connections (
	id UUID NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	provider VARCHAR(50) NOT NULL,
	account_id VARCHAR(255) NOT NULL,
	credentials_ciphertext BYTEA NOT NULL,
	settings JSONB DEFAULT '{}' NOT NULL,
	enabled BOOLEAN DEFAULT 'false' NOT NULL,
	verified_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_provider_connection_account UNIQUE (tenant_id, provider, account_id),
	CONSTRAINT uq_provider_connection_tenant_id UNIQUE (tenant_id, id)
)
""",
    """
CREATE TABLE revenue_os_lead_contacts (
	id UUID NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	lead_id UUID NOT NULL,
	channel VARCHAR(50) NOT NULL,
	address VARCHAR(320) NOT NULL,
	consent BOOLEAN DEFAULT 'false' NOT NULL,
	consent_source TEXT,
	last_inbound_at TIMESTAMP WITH TIME ZONE,
	is_friend BOOLEAN DEFAULT 'false' NOT NULL,
	recipient_eligible BOOLEAN DEFAULT 'false' NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_lead_contact_address UNIQUE (tenant_id, channel, address),
	CONSTRAINT uq_lead_contact_tenant_id UNIQUE (tenant_id, id),
	CONSTRAINT uq_lead_contact_tenant_lead_id UNIQUE (tenant_id, lead_id, id),
	CONSTRAINT fk_lead_contact_tenant_lead FOREIGN KEY(tenant_id, lead_id) REFERENCES revenue_os_leads (tenant_id, id)
)
""",
    """
CREATE TABLE revenue_os_outreach_campaigns (
	id UUID NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	name VARCHAR(255) NOT NULL,
	enabled BOOLEAN DEFAULT 'false' NOT NULL,
	language VARCHAR(16) DEFAULT 'en' NOT NULL,
	sender VARCHAR(320),
	offer TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_outreach_campaign_tenant_id UNIQUE (tenant_id, id)
)
""",
    """
CREATE TABLE revenue_os_outreach_suppressions (
	id UUID NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	channel VARCHAR(50) NOT NULL,
	address_hash VARCHAR(64) NOT NULL,
	reason TEXT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_outreach_suppression_address UNIQUE (tenant_id, channel, address_hash)
)
""",
    """
CREATE TABLE revenue_os_deals (
	id UUID NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	lead_id UUID NOT NULL,
	title VARCHAR(255) NOT NULL,
	amount_cents INTEGER,
	currency VARCHAR(3) DEFAULT 'THB' NOT NULL,
	checkout_url VARCHAR(2048),
	status VARCHAR(16) DEFAULT 'open' NOT NULL,
	lost_reason TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	closed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT fk_deal_tenant_lead FOREIGN KEY(tenant_id, lead_id) REFERENCES revenue_os_leads (tenant_id, id),
	CONSTRAINT ck_deal_amount_nonnegative CHECK (amount_cents >= 0),
	CONSTRAINT ck_deal_status CHECK (status IN ('open','won','lost'))
)
""",
    """
CREATE INDEX ix_deal_tenant_lead ON revenue_os_deals (tenant_id, lead_id)
""",
    """
CREATE TABLE revenue_os_outreach_messages (
	id UUID NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	lead_id UUID NOT NULL,
	contact_id UUID NOT NULL,
	connection_id UUID NOT NULL,
	campaign_id UUID,
	approval_id UUID,
	payload_ciphertext BYTEA,
	direction VARCHAR(3) DEFAULT 'out' NOT NULL,
	status VARCHAR(24) DEFAULT 'draft' NOT NULL,
	idempotency_key VARCHAR(255) NOT NULL,
	provider_message_id VARCHAR(255),
	provider_thread_id VARCHAR(255),
	sequence_step INTEGER DEFAULT '0' NOT NULL,
	scheduled_at TIMESTAMP WITH TIME ZONE,
	sent_at TIMESTAMP WITH TIME ZONE,
	received_at TIMESTAMP WITH TIME ZONE,
	retention_until TIMESTAMP WITH TIME ZONE,
	attempt_count INTEGER DEFAULT '0' NOT NULL,
	claim_expires_at TIMESTAMP WITH TIME ZONE,
	failure_reason TEXT,
	metadata JSONB DEFAULT '{}' NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_outreach_message_tenant_id UNIQUE (tenant_id, id),
	CONSTRAINT uq_outreach_message_idempotency UNIQUE (tenant_id, idempotency_key),
	CONSTRAINT fk_outreach_message_tenant_lead FOREIGN KEY(tenant_id, lead_id) REFERENCES revenue_os_leads (tenant_id, id),
	CONSTRAINT fk_outreach_message_tenant_contact FOREIGN KEY(tenant_id, lead_id, contact_id) REFERENCES revenue_os_lead_contacts (tenant_id, lead_id, id),
	CONSTRAINT fk_outreach_message_tenant_connection FOREIGN KEY(tenant_id, connection_id) REFERENCES revenue_os_provider_connections (tenant_id, id),
	CONSTRAINT fk_outreach_message_tenant_campaign FOREIGN KEY(tenant_id, campaign_id) REFERENCES revenue_os_outreach_campaigns (tenant_id, id),
	CONSTRAINT ck_outreach_message_direction CHECK (direction IN ('out','in')),
	CONSTRAINT ck_outreach_message_status CHECK (status IN ('draft','review','approved','scheduled','processing','sent','received','failed','cancelled','suppressed','pending_approval','queued','sending','unknown','deferred','delivered','read')),
	CONSTRAINT ck_outreach_message_counts CHECK (attempt_count >= 0 AND sequence_step >= 0),
	FOREIGN KEY(approval_id) REFERENCES revenue_os_approvals (id)
)
""",
    """
CREATE INDEX ix_outreach_message_tenant_lead ON revenue_os_outreach_messages (tenant_id, lead_id)
""",
    """
CREATE INDEX ix_outreach_message_dispatch ON revenue_os_outreach_messages (status, scheduled_at, claim_expires_at)
""",
    """
CREATE TABLE revenue_os_publication_attempts (
	id UUID NOT NULL,
	tenant_id VARCHAR(64) NOT NULL,
	connection_id UUID NOT NULL,
	payload_ciphertext BYTEA NOT NULL,
	idempotency_key VARCHAR(255) NOT NULL,
	status VARCHAR(24) DEFAULT 'draft' NOT NULL,
	provider_post_id VARCHAR(255),
	checkpoint JSONB DEFAULT '{}' NOT NULL,
	scheduled_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_publication_attempt_idempotency UNIQUE (tenant_id, idempotency_key),
	CONSTRAINT fk_publication_attempt_tenant_connection FOREIGN KEY(tenant_id, connection_id) REFERENCES revenue_os_provider_connections (tenant_id, id),
	CONSTRAINT ck_publication_attempt_status CHECK (status IN ('draft','review','approved','scheduled','processing','published','failed','cancelled','pending','unknown','deferred'))
)
""",
    """
CREATE INDEX ix_publication_attempt_dispatch ON revenue_os_publication_attempts (status, scheduled_at)
""",
)


def upgrade() -> None:
    # Existing case-sensitive uniqueness permits Alice/alice. Refuse to merge.
    op.execute("""
DO $$
BEGIN
    IF EXISTS (
        SELECT lower(email) FROM revenue_os_leads
        WHERE email IS NOT NULL GROUP BY lower(email) HAVING count(*) > 1
    ) THEN
        RAISE EXCEPTION 'Legacy lead email case-fold collisions require explicit reconciliation before 009';
    END IF;
END $$;
""")
    op.execute("ALTER TYPE leadstatus ADD VALUE IF NOT EXISTS 'NURTURE'")
    op.add_column(
        "revenue_os_leads",
        sa.Column(
            "tenant_id",
            sa.String(64),
            nullable=True,
            server_default="__legacy_unassigned__",
        ),
    )
    op.execute(
        "UPDATE revenue_os_leads SET tenant_id = '__legacy_unassigned__' WHERE tenant_id IS NULL"
    )
    op.alter_column("revenue_os_leads", "tenant_id", nullable=False)
    op.alter_column("revenue_os_leads", "email", type_=sa.String(320), nullable=True)
    op.drop_constraint("uq_leads_email", "revenue_os_leads", type_="unique")
    op.create_unique_constraint("uq_leads_tenant_id", "revenue_os_leads", ["tenant_id", "id"])
    op.create_index(
        "uq_leads_tenant_email",
        "revenue_os_leads",
        ["tenant_id", sa.text("lower(email)")],
        unique=True,
        postgresql_where=sa.text("email IS NOT NULL"),
    )
    for name, length in (
        ("company", 255),
        ("title", 255),
        ("website", 2048),
        ("country", 2),
        ("timezone", 64),
    ):
        op.add_column("revenue_os_leads", sa.Column(name, sa.String(length), nullable=True))
    for name in ("first_touch_at", "last_touch_at", "next_step_at"):
        op.add_column(
            "revenue_os_leads", sa.Column(name, sa.DateTime(timezone=True), nullable=True)
        )
    op.add_column(
        "revenue_os_leads",
        sa.Column("sequence_step", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "revenue_os_leads",
        sa.Column("sequence_paused", sa.Boolean(), nullable=False, server_default="true"),
    )
    op.add_column(
        "revenue_os_leads",
        sa.Column(
            "metadata",
            JSONB(),
            nullable=False,
            server_default="{}",
        ),
    )
    for statement in TABLE_SQL:
        op.execute(statement)


def downgrade() -> None:
    raise RuntimeError(
        "009_auto_post is forward-only: restore a verified pre-migration backup "
        "to avoid discarding tenant, DM-only, or outreach data."
    )
