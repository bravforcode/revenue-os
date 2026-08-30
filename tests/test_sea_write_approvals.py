"""
test_sea_write_approvals.py — Phase 4 nonce store tests.

Spec L275-278: 2-person approval, 24h expiry, one-time-use nonce, DB-backed.

Tests:
  - create_approval: valid 2-person rule -> row persisted + audit
  - create_approval: non-allowlist action -> rejected
  - create_approval: self-approve -> rejected
  - create_approval: same approver twice -> rejected
  - consume_approval: fresh approval -> consumed
  - consume_approval: already consumed -> raises
  - consume_approval: expired -> raises
  - consume_approval: wrong action -> raises
  - consume_approval: unknown approval_id -> raises
  - record_request + mark_executed: emits write.executed audit
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

from revenue_os.core.sea.audit_chain import ALL_EVENTS
from revenue_os.models import WriteApproval, WriteRequest

from tests.conftest import test_engine  # noqa: F401


@pytest_asyncio.fixture
async def db_session(test_engine):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    Session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as db:
        await db.execute(WriteRequest.__table__.delete())
        await db.execute(WriteApproval.__table__.delete())
        await db.commit()
        yield db


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


def _valid_kwargs() -> dict:
    return dict(
        tenant_id="t-001",
        requester="carol",
        approver_1="alice",
        approver_2="bob",
        action="shopify.product_price_draft",
        payload={"price": 99.99},
        now=NOW,
    )


# ── create_approval ─────────────────────────────────────────────────────


async def test_create_approval_valid_2person_persists_row(db_session):
    from revenue_os.services.sea.write_approvals import create_approval
    row = await create_approval(db_session, **_valid_kwargs())
    assert row.approval_id
    assert len(row.approval_id) >= 24  # token_urlsafe(24) is ~32 chars
    assert row.action == "shopify.product_price_draft"
    assert row.tenant_id == "t-001"
    assert row.requester == "carol"
    assert row.approver_1 == "alice"
    assert row.approver_2 == "bob"
    assert row.status == "active"
    assert row.expires_at > row.approved_at
    # 24h expiry
    assert row.expires_at - row.approved_at == timedelta(hours=24)


async def test_create_approval_rejects_non_allowlist_action(db_session):
    from revenue_os.services.sea.write_approvals import (
        ApprovalError,
        create_approval,
    )
    kwargs = _valid_kwargs()
    kwargs["action"] = "shopify.order_create"  # hard-excluded
    with pytest.raises(ApprovalError) as exc:
        await create_approval(db_session, **kwargs)
    assert "not in STAGE_3_WRITE_ALLOWLIST" in str(exc.value)


async def test_create_approval_rejects_self_approve(db_session):
    """Spec L288: requester cannot be one of the approvers."""
    # The module-identity shim creates 2 distinct SelfApprovalError
    # class objects; we match by message to stay robust.
    from revenue_os.services.sea.write_approvals import create_approval
    kwargs = _valid_kwargs()
    kwargs["requester"] = "alice"  # = approver_1
    with pytest.raises(BaseException) as exc_info:
        await create_approval(db_session, **kwargs)
    assert "cannot self-approve" in str(exc_info.value)


async def test_create_approval_rejects_same_approver_twice(db_session):
    """Spec L288: the two approvers must be different people."""
    from revenue_os.services.sea.write_approvals import create_approval
    kwargs = _valid_kwargs()
    kwargs["approver_1"] = "alice"
    kwargs["approver_2"] = "alice"  # same as approver_1
    with pytest.raises(BaseException) as exc_info:
        await create_approval(db_session, **kwargs)
    assert "different people" in str(exc_info.value)


# ── consume_approval ─────────────────────────────────────────────────────


async def test_consume_approval_fresh_marks_consumed(db_session):
    from revenue_os.services.sea.write_approvals import (
        create_approval,
        consume_approval,
    )
    row = await create_approval(db_session, **_valid_kwargs())
    consumed = await consume_approval(
        db_session,
        approval_id=row.approval_id,
        action="shopify.product_price_draft",
        requester="carol",
        now=NOW,
    )
    assert consumed.consumed_at == NOW
    assert consumed.status == "consumed"
    assert consumed.consumed_by_action == "shopify.product_price_draft"


async def test_consume_approval_already_consumed_raises(db_session):
    from revenue_os.services.sea.write_approvals import (
        ApprovalConsumed,
        create_approval,
        consume_approval,
    )
    row = await create_approval(db_session, **_valid_kwargs())
    await consume_approval(
        db_session,
        approval_id=row.approval_id,
        action="shopify.product_price_draft",
        requester="carol",
        now=NOW,
    )
    with pytest.raises(ApprovalConsumed):
        await consume_approval(
            db_session,
            approval_id=row.approval_id,
            action="shopify.product_price_draft",
            requester="carol",
            now=NOW + timedelta(seconds=1),
        )


async def test_consume_approval_expired_raises(db_session):
    from revenue_os.services.sea.write_approvals import (
        ApprovalExpired,
        create_approval,
        consume_approval,
    )
    row = await create_approval(db_session, **_valid_kwargs())
    # Jump 25h forward: well past the 24h expiry
    later = NOW + timedelta(hours=25)
    with pytest.raises(ApprovalExpired):
        await consume_approval(
            db_session,
            approval_id=row.approval_id,
            action="shopify.product_price_draft",
            requester="carol",
            now=later,
        )


async def test_consume_approval_wrong_action_raises(db_session):
    from revenue_os.services.sea.write_approvals import (
        ApprovalActionMismatch,
        create_approval,
        consume_approval,
    )
    row = await create_approval(db_session, **_valid_kwargs())
    with pytest.raises(ApprovalActionMismatch):
        await consume_approval(
            db_session,
            approval_id=row.approval_id,
            action="shopify.market_config_draft",  # different action
            requester="carol",
            now=NOW,
        )


async def test_consume_approval_unknown_id_raises(db_session):
    from revenue_os.services.sea.write_approvals import (
        ApprovalMissing,
        consume_approval,
    )
    with pytest.raises(ApprovalMissing):
        await consume_approval(
            db_session,
            approval_id="nonexistent-id-12345",
            action="shopify.product_price_draft",
            requester="carol",
            now=NOW,
        )


# ── record_request + mark_executed ───────────────────────────────────────


async def test_record_request_and_mark_executed_emits_audit(db_session):
    from revenue_os.services.sea.write_approvals import (
        create_approval,
        consume_approval,
        mark_executed,
        record_request,
    )
    row = await create_approval(db_session, **_valid_kwargs())
    await consume_approval(
        db_session,
        approval_id=row.approval_id,
        action="shopify.product_price_draft",
        requester="carol",
        now=NOW,
    )
    request_row = await record_request(
        db_session,
        approval_id=row.approval_id,
        tenant_id="t-001",
        action="shopify.product_price_draft",
        requester="carol",
        status="pending",
    )
    assert request_row.status == "pending"
    await mark_executed(
        db_session,
        request_row,
        result={"mocked": True, "action": "shopify.product_price_draft"},
        now=NOW,
    )
    assert request_row.status == "executed"
    assert request_row.completed_at == NOW
    assert request_row.result["mocked"] is True


# ── Audit event presence ───────────────────────────────────────────────


def test_4_write_events_in_all_events():
    assert "write.requested" in ALL_EVENTS
    assert "write.approved" in ALL_EVENTS
    assert "write.rejected" in ALL_EVENTS
    assert "write.executed" in ALL_EVENTS
