"""Frozen standalone core schema preceding SEA revision 004.

Revision ID: 003_add_oauth2_tables
Revises: None

Captured from the 57-table model at source commit 2398483, excluding the ten
004/005/007/008 tables and the audit hash columns/indexes owned by 004.
This historical PostgreSQL DDL intentionally has no runtime model imports.
Enums are created once; cyclic foreign keys are added after all tables exist.
Unnamed foreign keys receive stable baseline names to permit safe downgrade.
Do not regenerate this revision when application models change.
"""

from alembic import op

revision = "003_add_oauth2_tables"
down_revision = None
branch_labels = None
depends_on = None


UPGRADE_SQL = (
    """
CREATE TYPE orderstatus AS ENUM ('PENDING', 'PAID', 'PROCESSING', 'FULFILLED', 'REFUNDED', 'PARTIALLY_REFUNDED', 'CANCELLED', 'FRAUD')
""",
    """
CREATE TYPE ledgerentrytype AS ENUM ('CHARGE', 'REFUND', 'ADJUSTMENT', 'PAYOUT', 'FEE')
""",
    """
CREATE TYPE refundstatus AS ENUM ('PENDING', 'APPROVED', 'PROCESSING', 'PROCESSED', 'FAILED')
""",
    """
CREATE TYPE producttype AS ENUM ('LEAD_MAGNET', 'LOW_TICKET', 'CORE', 'SERVICE')
""",
    """
CREATE TYPE productstatus AS ENUM ('IDEA', 'VALIDATING', 'BUILDING', 'PUBLISHED', 'IMPROVING', 'ARCHIVED')
""",
    """
CREATE TYPE leadstatus AS ENUM ('NEW', 'CONTACTED', 'RESPONDED', 'QUALIFIED', 'PROPOSAL_SENT', 'NEGOTIATING', 'CONVERTED', 'LOST', 'DEMO', 'TRIAL', 'PAID')
""",
    """
CREATE TYPE campaignstatus AS ENUM ('DRAFT', 'ACTIVE', 'PAUSED', 'COMPLETED', 'ARCHIVED')
""",
    """
CREATE TYPE contentstatus AS ENUM ('IDEA', 'DRAFTED', 'PENDING_APPROVAL', 'APPROVED', 'POSTED', 'REJECTED')
""",
    """
CREATE TYPE approvalstatus AS ENUM ('PENDING', 'APPROVED', 'REJECTED', 'EXPIRED')
""",
    """
CREATE TYPE emailstatus AS ENUM ('PENDING', 'APPROVED_PENDING_SEND', 'SENDING', 'SENT', 'FAILED', 'CANCELLED', 'BOUNCED')
""",
    """
CREATE TYPE deliverystatus AS ENUM ('QUEUED', 'PROCESSING', 'DELIVERED', 'FAILED', 'CANCELLED')
""",
    """
CREATE TYPE incidentseverity AS ENUM ('LOW', 'MEDIUM', 'HIGH', 'CRITICAL')
""",
    """
CREATE TYPE agenttype AS ENUM ('VISIONARY', 'SALES', 'CHIEF_OF_STAFF', 'RESEARCH', 'SYSTEM')
""",
    """
CREATE TYPE bwcpmessagetype AS ENUM ('CAMPAIGN_CREATED', 'CAMPAIGN_PAUSED', 'CAMPAIGN_RESUMED', 'CAMPAIGN_TARGET_HIT', 'LEAD_IDENTIFIED', 'LEAD_SCORED', 'LEAD_CONVERTED', 'DRAFT_QUEUED', 'APPROVAL_REQUIRED', 'APPROVAL_APPROVED', 'APPROVAL_REJECTED', 'APPROVAL_EXPIRED', 'INCIDENT_CREATED', 'INCIDENT_RESOLVED', 'ORDER_FULFILLED', 'ORDER_REFUNDED')
""",
    """
CREATE TYPE ruletype AS ENUM ('MAX', 'MIN', 'ALLOW', 'DENY')
""",
    """
CREATE TYPE valuetype AS ENUM ('PERCENT', 'ABSOLUTE')
""",
    """
CREATE TYPE autonomymode AS ENUM ('OFF', 'SHADOW', 'LIMITED', 'FULL')
""",
    """
CREATE TYPE channeltype AS ENUM ('SHOPIFY', 'POD_SUPPLIER', 'SHOPEE', 'LAZADA', 'TIKTOK_SHOP', 'AMAZON', 'FX')
""",
    """
CREATE TYPE supplierstatus AS ENUM ('SUBMITTED', 'IN_PRODUCTION', 'SHIPPED', 'DELIVERED', 'FAILED')
""",
    """
CREATE TYPE affiliatestatus AS ENUM ('ACTIVE', 'PAUSED', 'BANNED')
""",
    """
CREATE TABLE revenue_os_token_revocations (
	id UUID NOT NULL,
	jti VARCHAR(36) NOT NULL,
	user_id VARCHAR(64),
	reason VARCHAR(50),
	revoked_at TIMESTAMP WITH TIME ZONE DEFAULT now(),
	expires_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT uq_token_revocation_jti UNIQUE (jti)
)
""",
    """
CREATE INDEX ix_token_revocation_expires_at ON revenue_os_token_revocations (expires_at)
""",
    """
CREATE TABLE revenue_os_products (
	id UUID NOT NULL,
	tenant_id VARCHAR(64),
	name VARCHAR(255) NOT NULL,
	slug VARCHAR(255) NOT NULL,
	type producttype NOT NULL,
	price_cents INTEGER,
	currency VARCHAR(3) NOT NULL,
	status productstatus NOT NULL,
	promise TEXT,
	target_audience TEXT,
	pain_points TEXT,
	deliverables TEXT,
	stripe_price_id VARCHAR(255),
	stripe_payment_link_url VARCHAR(500),
	gumroad_url VARCHAR(500),
	fulfillment_url VARCHAR(1000),
	fulfillment_instructions TEXT,
	supplier VARCHAR(100),
	supplier_cost_cents INTEGER,
	is_physical BOOLEAN NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_products_slug UNIQUE (slug)
)
""",
    """
CREATE INDEX ix_products_status ON revenue_os_products (status)
""",
    """
CREATE INDEX ix_products_type ON revenue_os_products (type)
""",
    """
CREATE INDEX ix_revenue_os_products_tenant_id ON revenue_os_products (tenant_id)
""",
    """
CREATE TABLE revenue_os_customers (
	id UUID NOT NULL,
	tenant_id VARCHAR(64),
	email VARCHAR(255) NOT NULL,
	name VARCHAR(255),
	stripe_customer_id VARCHAR(255),
	total_spent_cents INTEGER NOT NULL,
	first_purchase_at TIMESTAMP WITH TIME ZONE,
	last_purchase_at TIMESTAMP WITH TIME ZONE,
	tags JSONB,
	notes TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_customers_email UNIQUE (email)
)
""",
    """
CREATE INDEX ix_revenue_os_customers_tenant_id ON revenue_os_customers (tenant_id)
""",
    """
CREATE INDEX ix_customers_stripe_id ON revenue_os_customers (stripe_customer_id)
""",
    """
CREATE TABLE revenue_os_approvals (
	id UUID NOT NULL,
	object_type VARCHAR(100) NOT NULL,
	object_id UUID NOT NULL,
	product_id UUID,
	content_post_id UUID,
	ai_draft_id UUID,
	title VARCHAR(255),
	preview TEXT,
	status approvalstatus NOT NULL,
	requested_by_agent VARCHAR(100),
	ceo_notes TEXT,
	reason TEXT,
	requested_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	reviewed_at TIMESTAMP WITH TIME ZONE,
	expires_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE INDEX ix_approvals_status ON revenue_os_approvals (status)
""",
    """
CREATE INDEX ix_approvals_item_type_id ON revenue_os_approvals (object_type, object_id)
""",
    """
CREATE TABLE revenue_os_ai_drafts (
	id UUID NOT NULL,
	draft_type VARCHAR(100) NOT NULL,
	object_type VARCHAR(100),
	object_id UUID,
	lead_id UUID,
	campaign_id UUID,
	prompt TEXT,
	output TEXT NOT NULL,
	subject VARCHAR(998),
	model_used VARCHAR(100),
	anthropic_model VARCHAR(100),
	prompt_tokens INTEGER,
	completion_tokens INTEGER,
	approval_id UUID,
	approval_status VARCHAR(50) NOT NULL,
	generated_by_agent VARCHAR(100),
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE TABLE revenue_os_automation_locks (
	name VARCHAR(100) NOT NULL,
	owner VARCHAR(100) NOT NULL,
	locked_by_worker VARCHAR(255),
	locked_until TIMESTAMP WITH TIME ZONE NOT NULL,
	acquired_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	heartbeat_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (name)
)
""",
    """
CREATE INDEX ix_locks_expires_at ON revenue_os_automation_locks (locked_until)
""",
    """
CREATE TABLE revenue_os_automation_runs (
	id UUID NOT NULL,
	run_type VARCHAR(100) NOT NULL,
	status VARCHAR(50) NOT NULL,
	summary TEXT,
	metrics JSONB,
	error TEXT,
	started_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	finished_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id)
)
""",
    """
CREATE INDEX ix_automation_run_type_status ON revenue_os_automation_runs (run_type, status)
""",
    """
CREATE TABLE revenue_os_webhook_events (
	id UUID NOT NULL,
	platform VARCHAR(50),
	platform_event_id VARCHAR(255),
	provider VARCHAR(50) NOT NULL,
	event_id VARCHAR(255) NOT NULL,
	event_type VARCHAR(255),
	status VARCHAR(50) NOT NULL,
	processed BOOLEAN NOT NULL,
	payload JSONB,
	processing_error TEXT,
	retry_count INTEGER NOT NULL,
	received_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	processed_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_webhook_platform_event UNIQUE (platform, platform_event_id),
	CONSTRAINT uq_webhook_provider_event UNIQUE (provider, event_id)
)
""",
    """
CREATE INDEX ix_webhook_events_processed ON revenue_os_webhook_events (processed)
""",
    """
CREATE INDEX ix_webhook_events_platform_event ON revenue_os_webhook_events (platform, event_type)
""",
    """
CREATE TABLE revenue_os_metrics_daily (
	id UUID NOT NULL,
	date DATE NOT NULL,
	visits INTEGER NOT NULL,
	leads INTEGER NOT NULL,
	sales INTEGER NOT NULL,
	revenue_cents INTEGER NOT NULL,
	content_published INTEGER NOT NULL,
	email_sent INTEGER NOT NULL,
	service_inquiries INTEGER NOT NULL,
	conversion_rate FLOAT NOT NULL,
	notes TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_metrics_daily_date UNIQUE (date)
)
""",
    """
CREATE TABLE revenue_os_strategy_logs (
	id UUID NOT NULL,
	week_start DATE NOT NULL,
	summary TEXT,
	what_worked TEXT,
	what_failed TEXT,
	recommendations TEXT,
	top_3_actions TEXT,
	kill_list TEXT,
	double_down_list TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE TABLE revenue_os_audit_logs (
	id UUID NOT NULL,
	event_type VARCHAR(100) NOT NULL,
	object_type VARCHAR(100),
	object_id UUID,
	message TEXT NOT NULL,
	metadata JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE TABLE revenue_os_service_offers (
	id UUID NOT NULL,
	name VARCHAR(255) NOT NULL,
	price_min_cents INTEGER,
	price_max_cents INTEGER,
	promise TEXT,
	deliverables TEXT,
	status VARCHAR(50) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE TABLE revenue_os_tasks (
	id UUID NOT NULL,
	title VARCHAR(255) NOT NULL,
	description TEXT,
	priority INTEGER NOT NULL,
	category VARCHAR(100),
	status VARCHAR(50) NOT NULL,
	due_date DATE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	completed_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id)
)
""",
    """
CREATE TABLE outbox_events (
	id UUID NOT NULL,
	aggregate_type VARCHAR(100) NOT NULL,
	aggregate_id VARCHAR(255) NOT NULL,
	event_type VARCHAR(100) NOT NULL,
	payload JSONB NOT NULL,
	headers JSONB,
	correlation_id VARCHAR(255),
	causation_id VARCHAR(255),
	processed BOOLEAN NOT NULL,
	processed_at TIMESTAMP WITH TIME ZONE,
	retry_count INTEGER NOT NULL,
	last_error TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE INDEX ix_outbox_processed_at ON outbox_events (processed_at)
""",
    """
CREATE INDEX ix_outbox_aggregate ON outbox_events (aggregate_type, aggregate_id)
""",
    """
CREATE TABLE prompt_versions (
	id UUID NOT NULL,
	prompt_key VARCHAR(100) NOT NULL,
	version INTEGER NOT NULL,
	description TEXT,
	system_prompt TEXT NOT NULL,
	user_template TEXT,
	example_few_shot JSONB,
	model_config JSONB NOT NULL,
	expected_output_schema JSONB,
	is_active BOOLEAN NOT NULL,
	deprecated_at TIMESTAMP WITH TIME ZONE,
	total_calls INTEGER NOT NULL,
	avg_latency_ms FLOAT NOT NULL,
	success_rate FLOAT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE INDEX ix_prompt_active ON prompt_versions (prompt_key, is_active)
""",
    """
CREATE UNIQUE INDEX ix_prompt_version ON prompt_versions (prompt_key, version)
""",
    """
CREATE TABLE revenue_os_policy_rules (
	id UUID NOT NULL,
	action VARCHAR(50) NOT NULL,
	rule_type ruletype NOT NULL,
	value FLOAT,
	value_type valuetype NOT NULL,
	limited_multiplier FLOAT NOT NULL,
	scope VARCHAR(50) NOT NULL,
	scope_value VARCHAR(255),
	enabled BOOLEAN NOT NULL,
	priority INTEGER NOT NULL,
	description VARCHAR(500),
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE INDEX ix_policy_action_scope ON revenue_os_policy_rules (action, scope)
""",
    """
CREATE TABLE revenue_os_autonomy_state (
	id INTEGER NOT NULL,
	mode autonomymode NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE TABLE revenue_os_support_verifications (
	id UUID NOT NULL,
	email VARCHAR(320) NOT NULL,
	code_hash VARCHAR(64) NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	used_at TIMESTAMP WITH TIME ZONE,
	attempts INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE INDEX ix_support_verification_email ON revenue_os_support_verifications (email)
""",
    """
CREATE TABLE revenue_os_channel_connections (
	id UUID NOT NULL,
	channel channeltype NOT NULL,
	name VARCHAR(255) NOT NULL,
	enabled BOOLEAN NOT NULL,
	config JSONB NOT NULL,
	last_sync_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE TABLE revenue_os_ad_campaign_syncs (
	id UUID NOT NULL,
	platform VARCHAR(50) NOT NULL,
	platform_campaign_id VARCHAR(255) NOT NULL,
	name VARCHAR(255),
	status VARCHAR(50),
	daily_budget_cents INTEGER NOT NULL,
	spend_cents INTEGER NOT NULL,
	revenue_cents INTEGER NOT NULL,
	roas FLOAT NOT NULL,
	last_synced_at TIMESTAMP WITH TIME ZONE,
	metadata JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_ad_campaign_platform_id UNIQUE (platform, platform_campaign_id)
)
""",
    """
CREATE TABLE revenue_os_price_change_locks (
	product_id UUID NOT NULL,
	last_change_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	last_delta_percent FLOAT NOT NULL,
	PRIMARY KEY (product_id)
)
""",
    """
CREATE TABLE revenue_os_affiliates (
	id UUID NOT NULL,
	code VARCHAR(50) NOT NULL,
	email VARCHAR(320) NOT NULL,
	commission_percent FLOAT NOT NULL,
	status affiliatestatus NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	UNIQUE (code)
)
""",
    """
CREATE TABLE revenue_os_oauth_clients (
	id UUID NOT NULL,
	client_id VARCHAR(64) NOT NULL,
	client_name VARCHAR(255) NOT NULL,
	client_secret_hash VARCHAR(255),
	redirect_uris JSONB,
	scopes JSONB,
	is_confidential BOOLEAN NOT NULL,
	is_active BOOLEAN NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id)
)
""",
    """
CREATE INDEX ix_oauth_clients_active ON revenue_os_oauth_clients (is_active)
""",
    """
CREATE UNIQUE INDEX ix_revenue_os_oauth_clients_client_id ON revenue_os_oauth_clients (client_id)
""",
    """
CREATE TABLE revenue_os_oauth_token_revocations (
	id UUID NOT NULL,
	jti VARCHAR(64) NOT NULL,
	token_type VARCHAR(20) NOT NULL,
	user_id VARCHAR(64),
	revoked_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	UNIQUE (jti)
)
""",
    """
CREATE INDEX ix_oauth_revocations_expires_at ON revenue_os_oauth_token_revocations (expires_at)
""",
    """
CREATE INDEX ix_oauth_revocations_jti ON revenue_os_oauth_token_revocations (jti)
""",
    """
CREATE TABLE revenue_os_orders (
	id UUID NOT NULL,
	tenant_id VARCHAR(64),
	platform VARCHAR(50) NOT NULL,
	platform_order_id VARCHAR(255) NOT NULL,
	idempotency_key VARCHAR(255) NOT NULL,
	customer_id UUID,
	customer_email VARCHAR(320) NOT NULL,
	customer_name VARCHAR(255),
	product_id UUID,
	amount_cents INTEGER NOT NULL,
	currency VARCHAR(3) NOT NULL,
	status orderstatus NOT NULL,
	saga_state VARCHAR(100),
	stripe_payment_intent VARCHAR(255),
	metadata JSONB,
	notes TEXT,
	purchased_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_orders_product_id FOREIGN KEY(product_id) REFERENCES revenue_os_products (id),
	CONSTRAINT fk_baseline_orders_customer_id FOREIGN KEY(customer_id) REFERENCES revenue_os_customers (id),
	CONSTRAINT uq_orders_idempotency_key UNIQUE (idempotency_key),
	CONSTRAINT uq_orders_platform_order UNIQUE (platform, platform_order_id)
)
""",
    """
CREATE INDEX ix_orders_status ON revenue_os_orders (status)
""",
    """
CREATE INDEX ix_orders_created_at ON revenue_os_orders (created_at)
""",
    """
CREATE INDEX ix_orders_product_status ON revenue_os_orders (product_id, status)
""",
    """
CREATE INDEX ix_revenue_os_orders_tenant_id ON revenue_os_orders (tenant_id)
""",
    """
CREATE INDEX ix_orders_customer_email ON revenue_os_orders (customer_email)
""",
    """
CREATE TABLE revenue_os_subscriptions (
	id UUID NOT NULL,
	customer_id UUID,
	customer_email VARCHAR(320) NOT NULL,
	plan VARCHAR(50) NOT NULL,
	status VARCHAR(30) NOT NULL,
	stripe_subscription_id VARCHAR(255) NOT NULL,
	price_cents INTEGER NOT NULL,
	currency VARCHAR(3) NOT NULL,
	current_period_end TIMESTAMP WITH TIME ZONE,
	canceled_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_subscriptions_customer_id FOREIGN KEY(customer_id) REFERENCES revenue_os_customers (id),
	CONSTRAINT uq_subscriptions_stripe_id UNIQUE (stripe_subscription_id)
)
""",
    """
CREATE INDEX ix_subscriptions_status ON revenue_os_subscriptions (status)
""",
    """
CREATE INDEX ix_subscriptions_customer_email ON revenue_os_subscriptions (customer_email)
""",
    """
CREATE TABLE revenue_os_lead_magnets (
	id UUID NOT NULL,
	name VARCHAR(255) NOT NULL,
	slug VARCHAR(255) NOT NULL,
	target_product_id UUID,
	promise TEXT,
	file_url VARCHAR(500),
	landing_page_url VARCHAR(500),
	status VARCHAR(50) NOT NULL,
	opt_in_count INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_lead_magnets_slug UNIQUE (slug),
	CONSTRAINT ck_lead_magnets_opt_in_count_non_negative CHECK (opt_in_count >= 0),
	CONSTRAINT fk_baseline_lead_magnets_target_product_id FOREIGN KEY(target_product_id) REFERENCES revenue_os_products (id)
)
""",
    """
CREATE TABLE revenue_os_campaigns (
	id UUID NOT NULL,
	tenant_id VARCHAR(64),
	product_id UUID,
	name VARCHAR(255) NOT NULL,
	slug VARCHAR(255) NOT NULL,
	status campaignstatus NOT NULL,
	objective VARCHAR(100) NOT NULL,
	target_audience TEXT,
	offer_angle TEXT,
	primary_cta TEXT,
	utm_source VARCHAR(100),
	utm_medium VARCHAR(100),
	utm_campaign VARCHAR(150),
	budget_cents INTEGER NOT NULL,
	spend_cents INTEGER NOT NULL,
	target_revenue_cents INTEGER NOT NULL,
	actual_revenue_cents INTEGER NOT NULL,
	guardrails JSONB,
	metrics JSONB,
	paused_reason TEXT,
	start_date DATE,
	end_date DATE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_campaigns_product_id FOREIGN KEY(product_id) REFERENCES revenue_os_products (id),
	CONSTRAINT uq_revenue_campaign_slug UNIQUE (slug)
)
""",
    """
CREATE INDEX ix_campaign_status_product ON revenue_os_campaigns (status, product_id)
""",
    """
CREATE INDEX ix_revenue_os_campaigns_tenant_id ON revenue_os_campaigns (tenant_id)
""",
    """
CREATE TABLE revenue_os_content_ideas (
	id UUID NOT NULL,
	topic VARCHAR(255) NOT NULL,
	platform VARCHAR(50) NOT NULL,
	hook TEXT,
	angle TEXT,
	target_product_id UUID,
	score FLOAT NOT NULL,
	status contentstatus NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_content_ideas_target_product_id FOREIGN KEY(target_product_id) REFERENCES revenue_os_products (id)
)
""",
    """
CREATE TABLE revenue_os_channel_inventory (
	channel channeltype NOT NULL,
	product_id UUID NOT NULL,
	channel_stock INTEGER NOT NULL,
	stock_buffer INTEGER NOT NULL,
	listing_id VARCHAR(255),
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (channel, product_id),
	CONSTRAINT fk_baseline_channel_inventory_product_id FOREIGN KEY(product_id) REFERENCES revenue_os_products (id)
)
""",
    """
CREATE TABLE revenue_os_ledger_entries (
	tenant_id VARCHAR(64),
	id UUID NOT NULL,
	order_id UUID NOT NULL,
	entry_type ledgerentrytype NOT NULL,
	amount_cents INTEGER NOT NULL,
	currency VARCHAR(3) NOT NULL,
	description TEXT,
	stripe_balance_transaction_id VARCHAR(255),
	metadata JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT ck_ledger_nonzero CHECK (amount_cents != 0),
	CONSTRAINT fk_baseline_ledger_entries_order_id FOREIGN KEY(order_id) REFERENCES revenue_os_orders (id)
)
""",
    """
CREATE INDEX ix_revenue_os_ledger_entries_tenant_id ON revenue_os_ledger_entries (tenant_id)
""",
    """
CREATE INDEX ix_ledger_tenant_id ON revenue_os_ledger_entries (tenant_id)
""",
    """
CREATE INDEX ix_ledger_created_at ON revenue_os_ledger_entries (created_at)
""",
    """
CREATE INDEX ix_ledger_entry_type ON revenue_os_ledger_entries (entry_type)
""",
    """
CREATE INDEX ix_ledger_order_id ON revenue_os_ledger_entries (order_id)
""",
    """
CREATE TABLE revenue_os_refunds (
	id UUID NOT NULL,
	order_id UUID NOT NULL,
	customer_id UUID,
	platform VARCHAR(50) NOT NULL,
	platform_refund_id VARCHAR(255),
	amount_cents INTEGER NOT NULL,
	currency VARCHAR(3) NOT NULL,
	reason TEXT,
	status refundstatus NOT NULL,
	metadata JSONB,
	processed_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_refunds_customer_id FOREIGN KEY(customer_id) REFERENCES revenue_os_customers (id),
	CONSTRAINT uq_refund_platform_refund_id UNIQUE (platform, platform_refund_id),
	CONSTRAINT fk_baseline_refunds_order_id FOREIGN KEY(order_id) REFERENCES revenue_os_orders (id)
)
""",
    """
CREATE INDEX ix_refunds_order_id ON revenue_os_refunds (order_id)
""",
    """
CREATE INDEX ix_refund_order_status ON revenue_os_refunds (order_id, status)
""",
    """
CREATE TABLE revenue_os_entitlements (
	id UUID NOT NULL,
	order_id UUID NOT NULL,
	customer_email VARCHAR(320) NOT NULL,
	product_key VARCHAR(255) NOT NULL,
	granted_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE,
	revoked_at TIMESTAMP WITH TIME ZONE,
	metadata JSONB,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_entitlements_order_id FOREIGN KEY(order_id) REFERENCES revenue_os_orders (id)
)
""",
    """
CREATE INDEX ix_entitlements_product_key ON revenue_os_entitlements (product_key)
""",
    """
CREATE INDEX ix_entitlements_customer_email ON revenue_os_entitlements (customer_email)
""",
    """
CREATE TABLE revenue_os_leads (
	id UUID NOT NULL,
	email VARCHAR(255) NOT NULL,
	name VARCHAR(255),
	source VARCHAR(100),
	lead_magnet_id UUID,
	tags JSONB,
	score FLOAT NOT NULL,
	score_rationale TEXT,
	status leadstatus NOT NULL,
	notes TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_leads_lead_magnet_id FOREIGN KEY(lead_magnet_id) REFERENCES revenue_os_lead_magnets (id),
	CONSTRAINT uq_leads_email UNIQUE (email)
)
""",
    """
CREATE INDEX ix_leads_status ON revenue_os_leads (status)
""",
    """
CREATE INDEX ix_leads_score ON revenue_os_leads (score)
""",
    """
CREATE TABLE revenue_os_experiments (
	id UUID NOT NULL,
	campaign_id UUID,
	product_id UUID,
	name VARCHAR(255) NOT NULL,
	hypothesis TEXT NOT NULL,
	variant_a JSONB,
	variant_b JSONB,
	success_metric VARCHAR(100) NOT NULL,
	status VARCHAR(50) NOT NULL,
	result JSONB,
	started_at TIMESTAMP WITH TIME ZONE,
	ended_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_experiments_campaign_id FOREIGN KEY(campaign_id) REFERENCES revenue_os_campaigns (id),
	CONSTRAINT fk_baseline_experiments_product_id FOREIGN KEY(product_id) REFERENCES revenue_os_products (id)
)
""",
    """
CREATE INDEX ix_experiment_campaign_status ON revenue_os_experiments (campaign_id, status)
""",
    """
CREATE TABLE revenue_os_content_posts (
	id UUID NOT NULL,
	content_idea_id UUID,
	platform VARCHAR(50) NOT NULL,
	title VARCHAR(255),
	script TEXT,
	caption TEXT,
	cta TEXT,
	hashtags TEXT,
	status VARCHAR(50) NOT NULL,
	post_url VARCHAR(500),
	views INTEGER NOT NULL,
	likes INTEGER NOT NULL,
	comments INTEGER NOT NULL,
	clicks INTEGER NOT NULL,
	leads INTEGER NOT NULL,
	sales INTEGER NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	posted_at TIMESTAMP WITH TIME ZONE,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_content_posts_content_idea_id FOREIGN KEY(content_idea_id) REFERENCES revenue_os_content_ideas (id)
)
""",
    """
CREATE TABLE revenue_os_email_outbox (
	id UUID NOT NULL,
	order_id UUID,
	customer_id UUID,
	email_key VARCHAR(255),
	to_email VARCHAR(255) NOT NULL,
	to_name VARCHAR(255),
	subject VARCHAR(255) NOT NULL,
	body TEXT NOT NULL,
	html_body TEXT,
	text_body TEXT,
	from_email VARCHAR(320),
	reply_to VARCHAR(320),
	approval_id UUID,
	status emailstatus NOT NULL,
	scheduled_at TIMESTAMP WITH TIME ZONE,
	sent_at TIMESTAMP WITH TIME ZONE,
	resend_message_id VARCHAR(255),
	attempts INTEGER NOT NULL,
	retry_count INTEGER NOT NULL,
	last_error TEXT,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_email_outbox_approval_id FOREIGN KEY(approval_id) REFERENCES revenue_os_approvals (id),
	CONSTRAINT fk_baseline_email_outbox_order_id FOREIGN KEY(order_id) REFERENCES revenue_os_orders (id),
	CONSTRAINT uq_email_outbox_email_key UNIQUE (email_key),
	CONSTRAINT fk_baseline_email_outbox_customer_id FOREIGN KEY(customer_id) REFERENCES revenue_os_customers (id)
)
""",
    """
CREATE INDEX ix_email_outbox_status ON revenue_os_email_outbox (status)
""",
    """
CREATE TABLE revenue_os_incident_events (
	id UUID NOT NULL,
	severity incidentseverity NOT NULL,
	status VARCHAR(50) NOT NULL,
	source_agent VARCHAR(100),
	source VARCHAR(100),
	title VARCHAR(255) NOT NULL,
	description TEXT,
	message TEXT,
	affected_campaign_id UUID,
	affected_order_id UUID,
	bwcp_message_id UUID,
	metadata JSONB,
	resolved_at TIMESTAMP WITH TIME ZONE,
	resolution_notes TEXT,
	notified_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_incident_events_affected_campaign_id FOREIGN KEY(affected_campaign_id) REFERENCES revenue_os_campaigns (id),
	CONSTRAINT fk_baseline_incident_events_affected_order_id FOREIGN KEY(affected_order_id) REFERENCES revenue_os_orders (id)
)
""",
    """
CREATE INDEX ix_incidents_severity ON revenue_os_incident_events (severity)
""",
    """
CREATE INDEX ix_incident_status_severity ON revenue_os_incident_events (status, severity)
""",
    """
CREATE INDEX ix_incidents_created_at ON revenue_os_incident_events (created_at)
""",
    """
CREATE TABLE campaign_budget_snapshots (
	id UUID NOT NULL,
	campaign_id UUID NOT NULL,
	snapshot_date DATE NOT NULL,
	budget_cents INTEGER NOT NULL,
	spent_cents INTEGER NOT NULL,
	remaining_cents INTEGER NOT NULL,
	spend_percentage FLOAT NOT NULL,
	days_remaining INTEGER NOT NULL,
	projected_overrun BOOLEAN NOT NULL,
	attributed_revenue_cents INTEGER NOT NULL,
	roas FLOAT NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_campaign_budget_snapshots_campaign_id FOREIGN KEY(campaign_id) REFERENCES revenue_os_campaigns (id)
)
""",
    """
CREATE UNIQUE INDEX ix_campaign_snapshot_date ON campaign_budget_snapshots (campaign_id, snapshot_date)
""",
    """
CREATE TABLE revenue_os_supplier_orders (
	id UUID NOT NULL,
	order_id UUID NOT NULL,
	supplier VARCHAR(100) NOT NULL,
	supplier_order_ref VARCHAR(255),
	idempotency_key VARCHAR(255) NOT NULL,
	status supplierstatus NOT NULL,
	tracking_number VARCHAR(255),
	raw JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT uq_supplier_orders_idempotency_key UNIQUE (idempotency_key),
	CONSTRAINT fk_baseline_supplier_orders_order_id FOREIGN KEY(order_id) REFERENCES revenue_os_orders (id)
)
""",
    """
CREATE INDEX ix_supplier_orders_order_id ON revenue_os_supplier_orders (order_id)
""",
    """
CREATE TABLE revenue_os_affiliate_payouts (
	id UUID NOT NULL,
	affiliate_id UUID NOT NULL,
	order_id UUID NOT NULL,
	amount_cents INTEGER NOT NULL,
	status VARCHAR(30) NOT NULL,
	needs_review BOOLEAN NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_affiliate_payouts_order_id FOREIGN KEY(order_id) REFERENCES revenue_os_orders (id),
	CONSTRAINT fk_baseline_affiliate_payouts_affiliate_id FOREIGN KEY(affiliate_id) REFERENCES revenue_os_affiliates (id)
)
""",
    """
CREATE INDEX ix_affiliate_payouts_status ON revenue_os_affiliate_payouts (status)
""",
    """
CREATE TABLE revenue_os_lead_events (
	id UUID NOT NULL,
	lead_id UUID,
	email VARCHAR(255) NOT NULL,
	event VARCHAR(100) NOT NULL,
	event_id VARCHAR(255),
	source VARCHAR(100),
	content_post_id UUID,
	product_id UUID,
	metadata JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_lead_events_product_id FOREIGN KEY(product_id) REFERENCES revenue_os_products (id),
	CONSTRAINT uq_lead_event_public_id UNIQUE (event, email, event_id),
	CONSTRAINT fk_baseline_lead_events_lead_id FOREIGN KEY(lead_id) REFERENCES revenue_os_leads (id) ON DELETE CASCADE,
	CONSTRAINT fk_baseline_lead_events_content_post_id FOREIGN KEY(content_post_id) REFERENCES revenue_os_content_posts (id)
)
""",
    """
CREATE INDEX ix_lead_events_event_id ON revenue_os_lead_events (event_id)
""",
    """
CREATE INDEX ix_lead_events_email_event ON revenue_os_lead_events (email, event)
""",
    """
CREATE INDEX ix_lead_events_lead_created ON revenue_os_lead_events (lead_id, created_at)
""",
    """
CREATE TABLE revenue_os_attribution_events (
	id UUID NOT NULL,
	event_id VARCHAR(255),
	event_type VARCHAR(100) NOT NULL,
	campaign_id UUID,
	product_id UUID,
	content_post_id UUID,
	lead_id UUID,
	customer_id UUID,
	order_id UUID,
	source VARCHAR(100),
	medium VARCHAR(100),
	campaign VARCHAR(150),
	value_cents INTEGER NOT NULL,
	metadata JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_attribution_events_order_id FOREIGN KEY(order_id) REFERENCES revenue_os_orders (id),
	CONSTRAINT fk_baseline_attribution_events_lead_id FOREIGN KEY(lead_id) REFERENCES revenue_os_leads (id),
	CONSTRAINT fk_baseline_attribution_events_product_id FOREIGN KEY(product_id) REFERENCES revenue_os_products (id),
	CONSTRAINT fk_baseline_attribution_events_customer_id FOREIGN KEY(customer_id) REFERENCES revenue_os_customers (id),
	CONSTRAINT uq_attribution_event_id UNIQUE (event_id),
	CONSTRAINT fk_baseline_attribution_events_content_post_id FOREIGN KEY(content_post_id) REFERENCES revenue_os_content_posts (id),
	CONSTRAINT fk_baseline_attribution_events_campaign_id FOREIGN KEY(campaign_id) REFERENCES revenue_os_campaigns (id)
)
""",
    """
CREATE INDEX ix_attribution_campaign_event ON revenue_os_attribution_events (campaign_id, event_type)
""",
    """
CREATE INDEX ix_attribution_source_created ON revenue_os_attribution_events (source, created_at)
""",
    """
CREATE TABLE revenue_os_delivery_events (
	id UUID NOT NULL,
	order_id UUID NOT NULL,
	customer_id UUID,
	event_type VARCHAR(100) NOT NULL,
	delivery_type VARCHAR(100),
	channel VARCHAR(50) NOT NULL,
	status deliverystatus NOT NULL,
	email_outbox_id UUID,
	message TEXT,
	delivered_at TIMESTAMP WITH TIME ZONE,
	failed_at TIMESTAMP WITH TIME ZONE,
	failure_reason TEXT,
	metadata JSONB,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_delivery_events_email_outbox_id FOREIGN KEY(email_outbox_id) REFERENCES revenue_os_email_outbox (id),
	CONSTRAINT fk_baseline_delivery_events_customer_id FOREIGN KEY(customer_id) REFERENCES revenue_os_customers (id),
	CONSTRAINT fk_baseline_delivery_events_order_id FOREIGN KEY(order_id) REFERENCES revenue_os_orders (id)
)
""",
    """
CREATE INDEX ix_delivery_order_type ON revenue_os_delivery_events (order_id, event_type)
""",
    """
CREATE TABLE bwcp_messages (
	id UUID NOT NULL,
	conversation_id VARCHAR(255) NOT NULL,
	sender_agent agenttype NOT NULL,
	recipient_agent agenttype NOT NULL,
	message_type bwcpmessagetype NOT NULL,
	belief TEXT,
	will TEXT,
	can JSONB,
	plan JSONB,
	campaign_id UUID,
	lead_id UUID,
	approval_id UUID,
	incident_id UUID,
	delivered BOOLEAN NOT NULL,
	delivered_at TIMESTAMP WITH TIME ZONE,
	read_at TIMESTAMP WITH TIME ZONE,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_bwcp_messages_incident_id FOREIGN KEY(incident_id) REFERENCES revenue_os_incident_events (id),
	CONSTRAINT fk_baseline_bwcp_messages_approval_id FOREIGN KEY(approval_id) REFERENCES revenue_os_approvals (id),
	CONSTRAINT fk_baseline_bwcp_messages_campaign_id FOREIGN KEY(campaign_id) REFERENCES revenue_os_campaigns (id),
	CONSTRAINT fk_baseline_bwcp_messages_lead_id FOREIGN KEY(lead_id) REFERENCES revenue_os_leads (id)
)
""",
    """
CREATE INDEX ix_bwcp_sender_type ON bwcp_messages (sender_agent, message_type)
""",
    """
CREATE INDEX ix_bwcp_conversation ON bwcp_messages (conversation_id, created_at)
""",
    """
CREATE INDEX ix_bwcp_delivered ON bwcp_messages (delivered)
""",
    """
CREATE TABLE lead_score_history (
	id UUID NOT NULL,
	lead_id UUID NOT NULL,
	score INTEGER NOT NULL,
	previous_score INTEGER,
	delta INTEGER NOT NULL,
	email_domain_score INTEGER NOT NULL,
	source_score INTEGER NOT NULL,
	behavior_score INTEGER NOT NULL,
	recency_score INTEGER NOT NULL,
	ai_rationale TEXT,
	ai_model VARCHAR(100),
	triggered_by VARCHAR(100) NOT NULL,
	campaign_id UUID,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_lead_score_history_campaign_id FOREIGN KEY(campaign_id) REFERENCES revenue_os_campaigns (id),
	CONSTRAINT fk_baseline_lead_score_history_lead_id FOREIGN KEY(lead_id) REFERENCES revenue_os_leads (id)
)
""",
    """
CREATE INDEX ix_lead_score_history_lead_id ON lead_score_history (lead_id, created_at)
""",
    """
CREATE TABLE attribution_summaries (
	id UUID NOT NULL,
	period_type VARCHAR(20) NOT NULL,
	period_start DATE NOT NULL,
	period_end DATE NOT NULL,
	campaign_id UUID,
	lead_id UUID,
	touchpoints INTEGER NOT NULL,
	first_touch_date TIMESTAMP WITH TIME ZONE,
	last_touch_date TIMESTAMP WITH TIME ZONE,
	converted BOOLEAN NOT NULL,
	converted_at TIMESTAMP WITH TIME ZONE,
	conversion_value_cents INTEGER NOT NULL,
	attributed_revenue_cents INTEGER NOT NULL,
	channel_breakdown JSONB NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	updated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
	PRIMARY KEY (id),
	CONSTRAINT fk_baseline_attribution_summaries_lead_id FOREIGN KEY(lead_id) REFERENCES revenue_os_leads (id),
	CONSTRAINT fk_baseline_attribution_summaries_campaign_id FOREIGN KEY(campaign_id) REFERENCES revenue_os_campaigns (id)
)
""",
    """
CREATE INDEX ix_attribution_period ON attribution_summaries (period_type, period_start)
""",
    """
CREATE INDEX ix_attribution_campaign ON attribution_summaries (campaign_id, period_start)
""",
    """
ALTER TABLE revenue_os_ai_drafts ADD CONSTRAINT fk_baseline_ai_drafts_approval_id FOREIGN KEY(approval_id) REFERENCES revenue_os_approvals (id) ON DELETE SET NULL
""",
    """
ALTER TABLE revenue_os_approvals ADD CONSTRAINT fk_baseline_approvals_content_post_id FOREIGN KEY(content_post_id) REFERENCES revenue_os_content_posts (id) ON DELETE SET NULL
""",
    """
ALTER TABLE revenue_os_approvals ADD CONSTRAINT fk_baseline_approvals_ai_draft_id FOREIGN KEY(ai_draft_id) REFERENCES revenue_os_ai_drafts (id) ON DELETE SET NULL
""",
    """
ALTER TABLE revenue_os_approvals ADD CONSTRAINT fk_baseline_approvals_product_id FOREIGN KEY(product_id) REFERENCES revenue_os_products (id) ON DELETE SET NULL
""",
    """
ALTER TABLE revenue_os_ai_drafts ADD CONSTRAINT fk_baseline_ai_drafts_lead_id FOREIGN KEY(lead_id) REFERENCES revenue_os_leads (id)
""",
    """
ALTER TABLE revenue_os_ai_drafts ADD CONSTRAINT fk_baseline_ai_drafts_campaign_id FOREIGN KEY(campaign_id) REFERENCES revenue_os_campaigns (id)
""",
)

DOWNGRADE_SQL = (
    """
ALTER TABLE revenue_os_ai_drafts DROP CONSTRAINT fk_baseline_ai_drafts_approval_id
""",
    """
ALTER TABLE revenue_os_approvals DROP CONSTRAINT fk_baseline_approvals_content_post_id
""",
    """
ALTER TABLE revenue_os_approvals DROP CONSTRAINT fk_baseline_approvals_ai_draft_id
""",
    """
ALTER TABLE revenue_os_approvals DROP CONSTRAINT fk_baseline_approvals_product_id
""",
    """
ALTER TABLE revenue_os_ai_drafts DROP CONSTRAINT fk_baseline_ai_drafts_lead_id
""",
    """
ALTER TABLE revenue_os_ai_drafts DROP CONSTRAINT fk_baseline_ai_drafts_campaign_id
""",
    """
DROP TABLE attribution_summaries
""",
    """
DROP TABLE lead_score_history
""",
    """
DROP TABLE bwcp_messages
""",
    """
DROP TABLE revenue_os_delivery_events
""",
    """
DROP TABLE revenue_os_attribution_events
""",
    """
DROP TABLE revenue_os_lead_events
""",
    """
DROP TABLE revenue_os_affiliate_payouts
""",
    """
DROP TABLE revenue_os_supplier_orders
""",
    """
DROP TABLE campaign_budget_snapshots
""",
    """
DROP TABLE revenue_os_incident_events
""",
    """
DROP TABLE revenue_os_email_outbox
""",
    """
DROP TABLE revenue_os_content_posts
""",
    """
DROP TABLE revenue_os_experiments
""",
    """
DROP TABLE revenue_os_leads
""",
    """
DROP TABLE revenue_os_entitlements
""",
    """
DROP TABLE revenue_os_refunds
""",
    """
DROP TABLE revenue_os_ledger_entries
""",
    """
DROP TABLE revenue_os_channel_inventory
""",
    """
DROP TABLE revenue_os_content_ideas
""",
    """
DROP TABLE revenue_os_campaigns
""",
    """
DROP TABLE revenue_os_lead_magnets
""",
    """
DROP TABLE revenue_os_subscriptions
""",
    """
DROP TABLE revenue_os_orders
""",
    """
DROP TABLE revenue_os_oauth_token_revocations
""",
    """
DROP TABLE revenue_os_oauth_clients
""",
    """
DROP TABLE revenue_os_affiliates
""",
    """
DROP TABLE revenue_os_price_change_locks
""",
    """
DROP TABLE revenue_os_ad_campaign_syncs
""",
    """
DROP TABLE revenue_os_channel_connections
""",
    """
DROP TABLE revenue_os_support_verifications
""",
    """
DROP TABLE revenue_os_autonomy_state
""",
    """
DROP TABLE revenue_os_policy_rules
""",
    """
DROP TABLE prompt_versions
""",
    """
DROP TABLE outbox_events
""",
    """
DROP TABLE revenue_os_tasks
""",
    """
DROP TABLE revenue_os_service_offers
""",
    """
DROP TABLE revenue_os_audit_logs
""",
    """
DROP TABLE revenue_os_strategy_logs
""",
    """
DROP TABLE revenue_os_metrics_daily
""",
    """
DROP TABLE revenue_os_webhook_events
""",
    """
DROP TABLE revenue_os_automation_runs
""",
    """
DROP TABLE revenue_os_automation_locks
""",
    """
DROP TABLE revenue_os_ai_drafts
""",
    """
DROP TABLE revenue_os_approvals
""",
    """
DROP TABLE revenue_os_customers
""",
    """
DROP TABLE revenue_os_products
""",
    """
DROP TABLE revenue_os_token_revocations
""",
    """
DROP TYPE orderstatus
""",
    """
DROP TYPE ledgerentrytype
""",
    """
DROP TYPE refundstatus
""",
    """
DROP TYPE producttype
""",
    """
DROP TYPE productstatus
""",
    """
DROP TYPE leadstatus
""",
    """
DROP TYPE campaignstatus
""",
    """
DROP TYPE contentstatus
""",
    """
DROP TYPE approvalstatus
""",
    """
DROP TYPE emailstatus
""",
    """
DROP TYPE deliverystatus
""",
    """
DROP TYPE incidentseverity
""",
    """
DROP TYPE agenttype
""",
    """
DROP TYPE bwcpmessagetype
""",
    """
DROP TYPE ruletype
""",
    """
DROP TYPE valuetype
""",
    """
DROP TYPE autonomymode
""",
    """
DROP TYPE channeltype
""",
    """
DROP TYPE supplierstatus
""",
    """
DROP TYPE affiliatestatus
""",
)


def upgrade() -> None:
    for statement in UPGRADE_SQL:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_SQL:
        op.execute(statement)
