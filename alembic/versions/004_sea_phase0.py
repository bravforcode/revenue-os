"""Add Graxia SEA Proof-to-Profit Phase 0 tables + audit hash chain

Revision ID: 004_sea_phase0
Revises: 003_add_oauth2_tables
Create Date: 2026-08-30 21:00:00.000000

Adds 6 new tables per spec docs/superpowers/specs/2026-08-30-graxia-sea-proof-to-profit-design.md
and 2 columns to revenue_os_audit_logs for the SHA-256 hash chain (spec L252-253).

All new tables:
- Use __tablename__ = revenue_os_* to match repo convention
- All timestamps DateTime(timezone=True) per HR_25
- All monetary / FX values use Numeric(20, 8+) precision

Tables created:
  revenue_os_stage_gates           — StageGate persistence (spec L186-189)
  revenue_os_pii_workflow_registry  — PII quarantine registry (spec L229-239)
  revenue_os_pii_quarantine         — Encrypted PII quarantine rows (HR_15)
  revenue_os_hypotheses             — Hypothesis ledger (spec L221-222)
  revenue_os_import_batches         — Import idempotency tracking (HR_03)
  revenue_os_fx_rates               — Pinned FX rate rows (HR_25)

Columns added to revenue_os_audit_logs:
  prev_hash    VARCHAR(64) NOT NULL DEFAULT ''   — SHA-256 hex of previous event
  event_hash   VARCHAR(64) NOT NULL DEFAULT ''   — SHA-256 hex of this event
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB, NUMERIC


# revision identifiers, used by Alembic.
revision: str = '004_sea_phase0'
# Standalone snapshot: revisions 001-003 only ever existed in the monorepo
# origin (graxia/). This file is the base of the chain here, so the
# down_revision is None. (Was '003_add_oauth2_tables', which broke
# `alembic upgrade head` / ScriptDirectory.get_heads() with
# KeyError: '003_add_oauth2_tables' — and therefore the /ready gate's
# alembic check — everywhere outside the monorepo.)
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ── revenue_os_stage_gates ───────────────────────────────────────────
    op.create_table(
        'revenue_os_stage_gates',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('stage', sa.Integer(), nullable=False),
        sa.Column('build_id', sa.String(64), nullable=False),
        sa.Column('approver_roles', JSONB, nullable=False, server_default='[]'),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('scope_allowlist', JSONB, nullable=False, server_default='[]'),
        sa.Column('created_by', sa.String(64), nullable=False),
        sa.Column('is_active', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revoked_reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint('stage >= 0 AND stage <= 4', name='ck_stage_gates_range'),
    )
    op.create_index('ix_stage_gates_stage_active', 'revenue_os_stage_gates', ['stage', 'is_active'])
    op.create_index('ix_stage_gates_expires_at', 'revenue_os_stage_gates', ['expires_at'])

    # ── revenue_os_pii_workflow_registry ─────────────────────────────────
    op.create_table(
        'revenue_os_pii_workflow_registry',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('workflow_id', sa.String(64), nullable=False, unique=True),
        sa.Column('legal_basis', sa.Text(), nullable=False),
        sa.Column('created_by', sa.String(64), nullable=False),
        sa.Column('approver_graxia_operator', sa.String(64), nullable=False),
        sa.Column('approver_compliance_reviewer', sa.String(64), nullable=False),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='active'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('active','expired','revoked')", name='ck_pii_wf_status'),
    )
    op.create_index('ix_pii_wf_workflow_id', 'revenue_os_pii_workflow_registry', ['workflow_id'])
    op.create_index('ix_pii_wf_expires_at', 'revenue_os_pii_workflow_registry', ['expires_at'])

    # ── revenue_os_pii_quarantine (HR_15) ───────────────────────────────
    op.create_table(
        'revenue_os_pii_quarantine',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('workflow_id', sa.String(64), nullable=False),
        sa.Column('ciphertext', sa.LargeBinary(), nullable=False),
        sa.Column('data_key_wrapped', sa.LargeBinary(), nullable=False),
        sa.Column('nonce', sa.LargeBinary(), nullable=False),
        sa.Column('aad', sa.LargeBinary(), nullable=False),
        sa.Column('created_by', sa.String(64), nullable=False),
        sa.Column('retention_until', sa.DateTime(timezone=True), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('purged_at', sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index('ix_pii_q_workflow', 'revenue_os_pii_quarantine', ['workflow_id'])
    op.create_index('ix_pii_q_retention_until', 'revenue_os_pii_quarantine', ['retention_until'])

    # ── revenue_os_hypotheses ───────────────────────────────────────────
    op.create_table(
        'revenue_os_hypotheses',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('claim', sa.Text(), nullable=False),
        sa.Column('prior', sa.Numeric(20, 8), nullable=False),
        sa.Column('test', sa.Text(), nullable=False),
        sa.Column('metric_key', sa.String(128), nullable=False),
        sa.Column('pass_threshold', sa.Numeric(20, 8), nullable=False),
        sa.Column('owner', sa.String(64), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='open'),
        sa.Column('opened_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('evidence_refs', JSONB, nullable=True, server_default='[]'),
        sa.CheckConstraint("status IN ('open','pass','fail','revise')", name='ck_hypothesis_status'),
    )
    op.create_index('ix_hypotheses_metric_key', 'revenue_os_hypotheses', ['metric_key'])
    op.create_index('ix_hypothesis_status', 'revenue_os_hypotheses', ['status'])
    op.create_index('ix_hypothesis_owner', 'revenue_os_hypotheses', ['owner'])

    # ── revenue_os_import_batches (HR_03) ───────────────────────────────
    op.create_table(
        'revenue_os_import_batches',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('idempotency_key', sa.String(512), nullable=False, unique=True),
        sa.Column('tenant_id', sa.String(64), nullable=False),
        sa.Column('source_system', sa.String(64), nullable=False),
        sa.Column('source_dataset', sa.String(64), nullable=False),
        sa.Column('external_batch_id', sa.String(128), nullable=False),
        sa.Column('source_checksum', sa.String(128), nullable=False),
        sa.Column('row_count', sa.Integer(), nullable=False),
        sa.Column('schema_version', sa.String(32), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('rejected_reason', sa.Text(), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','completed','rejected_collision','rejected_validation')",
            name='ck_import_batch_status',
        ),
    )
    op.create_index('ix_import_batch_tenant', 'revenue_os_import_batches', ['tenant_id'])

    # ── revenue_os_fx_rates (HR_25) ─────────────────────────────────────
    op.create_table(
        'revenue_os_fx_rates',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('from_currency', sa.String(3), nullable=False),
        sa.Column('to_currency', sa.String(3), nullable=False),
        sa.Column('rate', sa.Numeric(20, 10), nullable=False),
        sa.Column('fx_source', sa.String(64), nullable=False),
        sa.Column('fx_observed_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('pinned', sa.Boolean(), nullable=False, server_default='true'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint('from_currency', 'to_currency', 'fx_observed_at', name='uq_fx_rate_obs'),
    )
    op.create_index('ix_fx_rate_pair', 'revenue_os_fx_rates', ['from_currency', 'to_currency'])

    # ── revenue_os_audit_logs: SHA-256 hash chain columns ───────────────
    # spec L252-253: "Tamper evidence uses a SHA-256 hash chain over canonical
    # event bytes plus the previous event hash."
    op.add_column(
        'revenue_os_audit_logs',
        sa.Column('prev_hash', sa.String(64), nullable=False, server_default=''),
    )
    op.add_column(
        'revenue_os_audit_logs',
        sa.Column('event_hash', sa.String(64), nullable=False, server_default=''),
    )
    op.create_index('ix_audit_logs_event_type', 'revenue_os_audit_logs', ['event_type'])
    op.create_index('ix_audit_logs_created_at', 'revenue_os_audit_logs', ['created_at'])


def downgrade() -> None:
    # Reverse order: audit log columns first (newest), then tables newest first
    op.drop_index('ix_audit_logs_created_at', 'revenue_os_audit_logs')
    op.drop_index('ix_audit_logs_event_type', 'revenue_os_audit_logs')
    op.drop_column('revenue_os_audit_logs', 'event_hash')
    op.drop_column('revenue_os_audit_logs', 'prev_hash')

    op.drop_index('ix_fx_rate_pair', 'revenue_os_fx_rates')
    op.drop_table('revenue_os_fx_rates')

    op.drop_index('ix_import_batch_tenant', 'revenue_os_import_batches')
    op.drop_table('revenue_os_import_batches')

    op.drop_index('ix_hypothesis_owner', 'revenue_os_hypotheses')
    op.drop_index('ix_hypothesis_status', 'revenue_os_hypotheses')
    op.drop_index('ix_hypotheses_metric_key', 'revenue_os_hypotheses')
    op.drop_table('revenue_os_hypotheses')

    op.drop_index('ix_pii_q_retention_until', 'revenue_os_pii_quarantine')
    op.drop_index('ix_pii_q_workflow', 'revenue_os_pii_quarantine')
    op.drop_table('revenue_os_pii_quarantine')

    op.drop_index('ix_pii_wf_expires_at', 'revenue_os_pii_workflow_registry')
    op.drop_index('ix_pii_wf_workflow_id', 'revenue_os_pii_workflow_registry')
    op.drop_table('revenue_os_pii_workflow_registry')

    op.drop_index('ix_stage_gates_expires_at', 'revenue_os_stage_gates')
    op.drop_index('ix_stage_gates_stage_active', 'revenue_os_stage_gates')
    op.drop_table('revenue_os_stage_gates')
