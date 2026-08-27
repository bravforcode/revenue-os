"""LINE OA approval service integration tests — verifies downstream triggers fire."""
import pytest
from unittest.mock import AsyncMock, patch
from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import ApprovalStatus, ProductStatus
from graxia.packages.revenue_os.models import Approval, AuditLog, Product
from graxia.packages.revenue_os.services.line_oa_service import (
    LineClient,
    _process_approval_decision,
)


@pytest.mark.asyncio
async def test_process_approval_decision_approved_uses_service(db_session: AsyncSession, monkeypatch):
    """Approving via LINE should delegate to ApprovalService.approve (audit logged)."""
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")

    product = Product(name="P", slug="p-int1", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="LINE Approve Test", preview="", status=ApprovalStatus.PENDING,
        requested_by_agent="test",
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    result = await _process_approval_decision(
        db_session, str(approval.id), "approved", "U-CEO", mock_client
    )

    assert result["action"] == "approved"

    # Verify audit log was created (ApprovalService.approve creates it)
    audit = (await db_session.execute(
        __import__('sqlalchemy').select(AuditLog).where(
            AuditLog.event_type == "approval.approved"
        )
    )).scalars().all()
    assert len(audit) == 1
    assert "LINE" in audit[0].message or "via LINE" in str(audit[0].metadata_)


@pytest.mark.asyncio
async def test_process_approval_decision_rejected_uses_service(db_session: AsyncSession, monkeypatch):
    """Rejecting via LINE should delegate to ApprovalService.reject (audit logged)."""
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")

    product = Product(name="P", slug="p-int2", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="LINE Reject Test", preview="", status=ApprovalStatus.PENDING,
        requested_by_agent="test",
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    result = await _process_approval_decision(
        db_session, str(approval.id), "rejected", "U-CEO", mock_client
    )

    assert result["action"] == "rejected"

    # Verify audit log was created
    audit = (await db_session.execute(
        __import__('sqlalchemy').select(AuditLog).where(
            AuditLog.event_type == "approval.rejected"
        )
    )).scalars().all()
    assert len(audit) == 1


@pytest.mark.asyncio
async def test_process_approval_decision_not_found(db_session: AsyncSession, monkeypatch):
    """Non-existent approval should return not_found."""
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")
    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    result = await _process_approval_decision(
        db_session, "00000000-0000-0000-0000-000000000000", "approved", "U-CEO", mock_client
    )
    assert result["action"] == "not_found"


@pytest.mark.asyncio
async def test_process_approval_decision_already_decided(db_session: AsyncSession, monkeypatch):
    """Already-decided approval should return already_decided."""
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")

    product = Product(name="P", slug="p-int3", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Already Done", preview="", status=ApprovalStatus.APPROVED,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    result = await _process_approval_decision(
        db_session, str(approval.id), "approved", "U-CEO", mock_client
    )
    assert result["action"] == "already_decided"
