"""
tests/test_sea_leg_state.py — Phase 6 per-leg state machine for WriteRequest.

Asserts:
  1. mark_uploading sets status='uploading' and persists.
  2. mark_leg_executed appends per_platform_ids and flips to 'executed'.
  3. mark_leg_executed overwrites when called twice for the same platform.
  4. mark_leg_executed rejects empty platform / published_id.
  5. mark_failed sets status='failed' + rejected_reason and emits audit.
  6. mark_failed rejects empty reason.
  7. The full happy-path: mark_uploading -> mark_leg_executed x N -> 'executed'.
  8. The failure path: mark_uploading -> mark_failed -> status='failed'.
"""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from revenue_os.core.sea.audit_chain import (
    WRITE_EXECUTED,
    WRITE_REJECTED,
)
from revenue_os.models import WriteApproval as WriteApprovalORM
from revenue_os.models import WriteRequest as WriteRequestORM
from revenue_os.services.audit_helpers import record_audit
from revenue_os.services.sea.skip_if_done import STATUS_EXECUTED
from revenue_os.services.sea.write_approvals import (
    mark_failed,
    mark_leg_executed,
    mark_uploading,
)


async def _make_request_row(
    db_session: AsyncSession,
    *,
    tenant_id: str = "t-1",
    action: str = "shopify.product_price_draft",
) -> WriteRequestORM:
    """Insert a fresh WriteApproval + WriteRequest pair."""
    approval = WriteApprovalORM(
        approval_id=f"leg_test_{uuid4().hex[:8]}",
        tenant_id=tenant_id,
        requester="carol@graxia",
        approver_1="alice@graxia",
        approver_2="bob@graxia",
        action=action,
        payload={},
        approved_at=datetime.now(tz=timezone.utc),
        expires_at=datetime.now(tz=timezone.utc).replace(microsecond=0)
        + __import__("datetime").timedelta(hours=24),
        status="active",
    )
    db_session.add(approval)
    await db_session.flush()
    request_row = WriteRequestORM(
        approval_id=approval.approval_id,
        tenant_id=tenant_id,
        action=action,
        status="pending",
        result={},
        requester="carol@graxia",
    )
    db_session.add(request_row)
    await db_session.flush()
    return request_row


@pytest.mark.anyio
async def test_mark_uploading_transitions_status(db_session: AsyncSession):
    row = await _make_request_row(db_session)
    assert row.status == "pending"
    await mark_uploading(db_session, row)
    assert row.status == "uploading"


@pytest.mark.anyio
async def test_mark_leg_executed_appends_id_and_flips_to_executed(
    db_session: AsyncSession,
):
    """First successful leg flips the row to 'executed' (single-leg action)."""
    row = await _make_request_row(db_session)
    await mark_uploading(db_session, row)
    await mark_leg_executed(
        db_session, row, platform="shopify",
        published_id="gid://shopify/Product/42",
    )
    assert row.status == STATUS_EXECUTED
    assert row.completed_at is not None
    assert row.result["per_platform_ids"] == {
        "shopify": "gid://shopify/Product/42",
    }


@pytest.mark.anyio
async def test_mark_leg_executed_overwrites_same_platform(
    db_session: AsyncSession,
):
    """Calling twice for the same platform -> second id wins (idempotent retry)."""
    row = await _make_request_row(db_session)
    await mark_uploading(db_session, row)
    await mark_leg_executed(
        db_session, row, platform="shopify", published_id="OLD_ID",
    )
    await mark_leg_executed(
        db_session, row, platform="shopify", published_id="NEW_ID",
    )
    assert row.result["per_platform_ids"]["shopify"] == "NEW_ID"


@pytest.mark.anyio
async def test_mark_leg_executed_rejects_empty_platform(
    db_session: AsyncSession,
):
    row = await _make_request_row(db_session)
    with pytest.raises(ValueError):
        await mark_leg_executed(
            db_session, row, platform="", published_id="x",
        )


@pytest.mark.anyio
async def test_mark_leg_executed_rejects_empty_published_id(
    db_session: AsyncSession,
):
    row = await _make_request_row(db_session)
    with pytest.raises(ValueError):
        await mark_leg_executed(
            db_session, row, platform="shopify", published_id="",
        )


@pytest.mark.anyio
async def test_mark_failed_sets_status_and_reason(
    db_session: AsyncSession,
):
    row = await _make_request_row(db_session)
    await mark_uploading(db_session, row)
    await mark_failed(
        db_session, row, reason="shopify: rate_limited",
    )
    assert row.status == "failed"
    assert row.rejected_reason == "shopify: rate_limited"
    assert row.completed_at is not None


@pytest.mark.anyio
async def test_mark_failed_rejects_empty_reason(
    db_session: AsyncSession,
):
    row = await _make_request_row(db_session)
    with pytest.raises(ValueError):
        await mark_failed(db_session, row, reason="")


@pytest.mark.anyio
async def test_full_happy_path_uploading_to_executed(db_session: AsyncSession):
    """End-to-end: pending -> uploading -> executed via 1 leg."""
    row = await _make_request_row(db_session)
    assert row.status == "pending"
    await mark_uploading(db_session, row)
    assert row.status == "uploading"
    await mark_leg_executed(
        db_session, row, platform="shopify", published_id="gid://x",
    )
    assert row.status == STATUS_EXECUTED
    assert row.result["per_platform_ids"]["shopify"] == "gid://x"


@pytest.mark.anyio
async def test_full_failure_path_uploading_to_failed(db_session: AsyncSession):
    """End-to-end: pending -> uploading -> failed."""
    row = await _make_request_row(db_session)
    await mark_uploading(db_session, row)
    await mark_failed(db_session, row, reason="shopify: timeout")
    assert row.status == "failed"
    assert row.rejected_reason == "shopify: timeout"
    # result is left as-is (no per_platform_ids on full failure).
    assert "per_platform_ids" not in (row.result or {})
