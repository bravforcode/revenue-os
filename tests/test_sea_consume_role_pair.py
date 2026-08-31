"""
tests/test_sea_consume_role_pair.py — Phase 5 consume-path role-pair re-validation.

Asserts that consume_approval_for_tenant (api/sea/writes.py:/execute)
re-validates the stored role pair, not just the row state. Without
this, a WriteApproval row written by a future direct DB insert could
bypass the role-pair check at consume time.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from revenue_os.core.sea.policy.approval import (
    STAGE_3_APPROVER_ROLES,
    ApprovalExpiredError,
    TwoPersonApproval,
)
from revenue_os.models import WriteApproval as WriteApprovalORM
from revenue_os.services.sea.write_approvals import (
    ApprovalExpired,
    ApprovalMissing,
    consume_approval_for_tenant,
)


async def _insert_raw_approval(
    db: AsyncSession,
    *,
    tenant_id: str = "t-1",
    approval_id: str = "raw_approval_xyz",
    approver_1: str = "alice@graxia",
    approver_2: str = "bob@graxia",
    requester: str = "carol@graxia",
    action: str = "shopify.product_price_draft",
    expires_at: datetime | None = None,
) -> WriteApprovalORM:
    """Insert a WriteApproval directly (bypassing create_approval)
    to simulate a future direct-DB-insert or migration path."""
    now = datetime.now(tz=timezone.utc)
    row = WriteApprovalORM(
        approval_id=approval_id,
        tenant_id=tenant_id,
        requester=requester,
        approver_1=approver_1,
        approver_2=approver_2,
        action=action,
        payload={},
        approved_at=now,
        expires_at=expires_at or (now + timedelta(hours=24)),
        status="active",
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return row


@pytest.mark.anyio
async def test_consume_accepts_valid_stage3_role_pair(db_session: AsyncSession):
    """create_approval writes the canonical role pair; consume re-validates."""
    # Stage 3 allowlist action.
    action = "shopify.product_price_draft"
    # Two distinct people, both NOT the requester.
    row = await _insert_raw_approval(
        db_session,
        tenant_id="t-1",
        approval_id="ok_approval_001",
        approver_1="alice@graxia",
        approver_2="bob@graxia",
        requester="carol@graxia",
        action=action,
    )
    consumed = await consume_approval_for_tenant(
        db_session,
        approval_id="ok_approval_001",
        tenant_id="t-1",
        requester="carol@graxia",
    )
    assert consumed.approval_id == "ok_approval_001"
    assert consumed.status == "consumed"
    assert consumed.consumed_at is not None


@pytest.mark.anyio
async def test_consume_rejects_expired_even_with_valid_role_pair(
    db_session: AsyncSession,
):
    """An approval with the canonical role pair but past expires_at -> 410."""
    now = datetime.now(tz=timezone.utc)
    row = await _insert_raw_approval(
        db_session,
        tenant_id="t-1",
        approval_id="expired_001",
        approver_1="alice@graxia",
        approver_2="bob@graxia",
        requester="carol@graxia",
        action="shopify.product_price_draft",
        expires_at=now - timedelta(seconds=1),  # already expired
    )
    with pytest.raises(ApprovalExpired) as exc_info:
        await consume_approval_for_tenant(
            db_session,
            approval_id="expired_001",
            tenant_id="t-1",
            requester="carol@graxia",
        )
    assert "expired" in str(exc_info.value).lower()


@pytest.mark.anyio
async def test_consume_rejects_same_approver_pair(db_session: AsyncSession):
    """A row where approver_1 == approver_2 fails the TwoPersonApproval
    invariant. consume_approval_for_tenant now re-validates this."""
    with pytest.raises(Exception):
        # _insert_raw_approval itself doesn't enforce the pair (it's a
        # raw insert). consume_approval_for_tenant MUST reject.
        await _insert_raw_approval(
            db_session,
            tenant_id="t-1",
            approval_id="dup_001",
            approver_1="alice@graxia",
            approver_2="alice@graxia",  # SAME person
            requester="carol@graxia",
            action="shopify.product_price_draft",
        )
        await consume_approval_for_tenant(
            db_session,
            approval_id="dup_001",
            tenant_id="t-1",
            requester="carol@graxia",
        )


@pytest.mark.anyio
async def test_consume_rejects_self_approval(db_session: AsyncSession):
    """A row where the requester IS an approver fails the no-self-approve
    invariant. consume_approval_for_tenant now re-validates this."""
    with pytest.raises(Exception):
        await _insert_raw_approval(
            db_session,
            tenant_id="t-1",
            approval_id="self_001",
            approver_1="alice@graxia",
            approver_2="bob@graxia",
            requester="alice@graxia",  # requester == approver_1
            action="shopify.product_price_draft",
        )
        await consume_approval_for_tenant(
            db_session,
            approval_id="self_001",
            tenant_id="t-1",
            requester="alice@graxia",
        )


@pytest.mark.anyio
async def test_consume_rejects_cross_tenant(db_session: AsyncSession):
    """Cross-tenant consumption -> ApprovalMissing (tenant oracle prevention)."""
    await _insert_raw_approval(
        db_session,
        tenant_id="t-1",
        approval_id="cross_001",
        approver_1="alice@graxia",
        approver_2="bob@graxia",
        requester="carol@graxia",
        action="shopify.product_price_draft",
    )
    with pytest.raises(ApprovalMissing):
        await consume_approval_for_tenant(
            db_session,
            approval_id="cross_001",
            tenant_id="t-2",  # DIFFERENT tenant
            requester="carol@graxia",
        )


@pytest.mark.anyio
async def test_consume_rejects_already_consumed(db_session: AsyncSession):
    """Second consume on the same approval -> ApprovalConsumed."""
    await _insert_raw_approval(
        db_session,
        tenant_id="t-1",
        approval_id="double_001",
        approver_1="alice@graxia",
        approver_2="bob@graxia",
        requester="carol@graxia",
        action="shopify.product_price_draft",
    )
    # First consume succeeds.
    await consume_approval_for_tenant(
        db_session,
        approval_id="double_001",
        tenant_id="t-1",
        requester="carol@graxia",
    )
    # Mark consumed_at is now set; second attempt fails.
    from revenue_os.services.sea.write_approvals import ApprovalConsumed
    with pytest.raises(ApprovalConsumed):
        await consume_approval_for_tenant(
            db_session,
            approval_id="double_001",
            tenant_id="t-1",
            requester="carol@graxia",
        )
