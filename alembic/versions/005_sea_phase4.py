"""Add Graxia SEA Phase 4 agency write tables (write_approvals + write_requests)

Revision ID: 005_sea_phase4
Revises: 004_sea_phase0
Create Date: 2026-08-31 04:30:00.000000

Adds 2 new tables for the Phase 4 agency write flow:

  revenue_os_write_approvals - two-person approval nonce
    (spec L275-278: tenant_owner + graxia_operator, 24h expiry, one-time-use)

  revenue_os_write_requests - audit trail of executed/attempted writes
    (status: pending | executed | rejected | failed)

Both tables are tenant-scoped (HR_15 minimum-necessary principle + multi-
tenant isolation). All timestamps DateTime(timezone=True) per HR_25.

Refuses to add write_approvals.request_id FK to write_requests (loose
coupling: an approval is consumed by exactly one request, but the FK
would force coupling of models and complicate future batch writes).
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, UUID

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '005_sea_phase4'
down_revision: str | None = '004_sea_phase0'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # ── revenue_os_write_approvals ────────────────────────────────────
    op.create_table(
        'revenue_os_write_approvals',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('approval_id', sa.String(64), nullable=False, unique=True),
        sa.Column('tenant_id', sa.String(64), nullable=False),
        sa.Column('requester', sa.String(64), nullable=False),
        sa.Column('approver_1', sa.String(64), nullable=False),
        sa.Column('approver_2', sa.String(64), nullable=False),
        sa.Column('action', sa.String(64), nullable=False),
        sa.Column('payload', JSONB, nullable=False, server_default='{}'),
        sa.Column('approved_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('consumed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('consumed_by_action', sa.String(64), nullable=True),
        sa.Column('status', sa.String(16), nullable=False, server_default='active'),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.CheckConstraint(
            "status IN ('active','consumed','expired','revoked')",
            name='ck_write_approval_status',
        ),
    )
    op.create_index(
        'ix_write_approval_tenant', 'revenue_os_write_approvals', ['tenant_id'],
    )
    op.create_index(
        'ix_write_approval_expires_at', 'revenue_os_write_approvals', ['expires_at'],
    )

    # ── revenue_os_write_requests ─────────────────────────────────────
    op.create_table(
        'revenue_os_write_requests',
        sa.Column('id', UUID(as_uuid=True), primary_key=True),
        sa.Column('approval_id', sa.String(64), nullable=False),
        sa.Column('tenant_id', sa.String(64), nullable=False),
        sa.Column('action', sa.String(64), nullable=False),
        sa.Column('status', sa.String(16), nullable=False, server_default='pending'),
        sa.Column('result', JSONB, nullable=True),
        sa.Column('rejected_reason', sa.Text(), nullable=True),
        sa.Column('requested_at', sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('requester', sa.String(64), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending','executed','rejected','failed')",
            name='ck_write_request_status',
        ),
    )
    op.create_index(
        'ix_write_request_approval_id', 'revenue_os_write_requests', ['approval_id'],
    )
    op.create_index(
        'ix_write_request_tenant', 'revenue_os_write_requests', ['tenant_id'],
    )
    op.create_index(
        'ix_write_request_status', 'revenue_os_write_requests', ['status'],
    )


def downgrade() -> None:
    op.drop_index('ix_write_request_status', 'revenue_os_write_requests')
    op.drop_index('ix_write_request_tenant', 'revenue_os_write_requests')
    op.drop_index('ix_write_request_approval_id', 'revenue_os_write_requests')
    op.drop_table('revenue_os_write_requests')

    op.drop_index('ix_write_approval_expires_at', 'revenue_os_write_approvals')
    op.drop_index('ix_write_approval_tenant', 'revenue_os_write_approvals')
    op.drop_table('revenue_os_write_approvals')
