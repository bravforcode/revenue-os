"""Phase 7+ tenant memberships.

Revision ID: 007_sea_tenant_memberships
Revises: 006_sea_phase6_leg_state
Create Date: 2026-09-02

Adds revenue_os_tenant_memberships (id, tenant_id, user_id, role,
created_at, updated_at). Composite unique (tenant_id, user_id).
Single-column index on tenant_id for fast lookups by tenant.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "007_sea_tenant_memberships"
down_revision = "006_sea_phase6_leg_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "revenue_os_tenant_memberships",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", "user_id", name="uq_revenue_os_tenant_memberships_tenant_user"),
    )
    op.create_index(
        "ix_revenue_os_tenant_memberships_tenant_id",
        "revenue_os_tenant_memberships",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_revenue_os_tenant_memberships_tenant_id", table_name="revenue_os_tenant_memberships")
    op.drop_table("revenue_os_tenant_memberships")
