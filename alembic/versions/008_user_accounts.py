"""User accounts persistence.

Revision ID: 008_user_accounts
Revises: 007_sea_tenant_memberships
Create Date: 2026-09-07

Adds revenue_os_users (id, email, name, hashed_password, role,
is_active, tenant_id, created_at, updated_at). Unique on email;
index on role for admin user-management queries.

Previously the standalone user store was an in-memory dict in
services/auth_service.py (_users_db), which lost every account on
process restart. The dict remains as a read-through cache (tests
depend on it); the DB row is the source of truth across restarts.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op


revision = "008_user_accounts"
down_revision = "007_sea_tenant_memberships"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "revenue_os_users",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=True),
        sa.Column("hashed_password", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=50), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("tenant_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_index(
        "ix_users_role",
        "revenue_os_users",
        ["role"],
    )


def downgrade() -> None:
    op.drop_index("ix_users_role", table_name="revenue_os_users")
    op.drop_table("revenue_os_users")
