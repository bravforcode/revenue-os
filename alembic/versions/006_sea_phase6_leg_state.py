"""Add 'uploading' status to revenue_os_write_requests.

Revision ID: 006_sea_phase6_leg_state
Revises: 005_sea_phase4
Create Date: 2026-08-31 17:00:00.000000

Phase 6 (auto-post pattern adaptation): the WriteRequest state machine
extends from {pending, executed, rejected, failed} to include
'uploading' (per-leg in-flight state). This matches the auto-post
reels_queue state machine (C:\auto-post\backend\models\social.py:
ReelQueueItem.status).

The 'uploading' status lets the dashboard show "leg X published,
waiting on leg Y" instead of a binary pending/executed view. Per-leg
audit events (write.leg.executed) fire as each platform returns;
only when ALL legs have published_ids (or have been skipped) does
the row flip to 'executed'.

The check constraint is dropped and re-created in one transaction
to avoid a window where the constraint is in a half-valid state.
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '006_sea_phase6_leg_state'
down_revision: str | None = '005_sea_phase4'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint(
        'ck_write_request_status',
        'revenue_os_write_requests',
        type_='check',
    )
    op.create_check_constraint(
        'ck_write_request_status',
        'revenue_os_write_requests',
        "status IN ('pending','uploading','executed','rejected','failed')",
    )


def downgrade() -> None:
    op.drop_constraint(
        'ck_write_request_status',
        'revenue_os_write_requests',
        type_='check',
    )
    op.create_check_constraint(
        'ck_write_request_status',
        'revenue_os_write_requests',
        "status IN ('pending','executed','rejected','failed')",
    )
