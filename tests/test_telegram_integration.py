"""Telegram approval service integration tests — verifies downstream triggers fire."""
import json
import pytest
from unittest.mock import AsyncMock
from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import ApprovalStatus, ProductStatus
from graxia.packages.revenue_os.models import Approval, AuditLog, Product
from graxia.packages.revenue_os.services.telegram_service import (
    TelegramClient,
    _process_approval_decision,
)


@pytest.mark.asyncio
async def test_process_decision_approved_uses_service(db_session: AsyncSession, monkeypatch):
    """Approving via Telegram should delegate to ApprovalService.approve (audit logged)."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")

    product = Product(name="P", slug="tg-int1", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Telegram Approve Test", preview="", status=ApprovalStatus.PENDING,
        requested_by_agent="test",
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    result = await _process_approval_decision(
        db_session, str(approval.id), "approved", mock_client
    )
    assert result["action"] == "approved"

    # Verify audit log was created
    import sqlalchemy as sa
    audit = (await db_session.execute(
        sa.select(AuditLog).where(AuditLog.event_type == "approval.approved")
    )).scalars().all()
    assert len(audit) == 1
    assert "Telegram" in audit[0].message or "via Telegram" in str(audit[0].metadata_)


@pytest.mark.asyncio
async def test_process_decision_rejected_uses_service(db_session: AsyncSession, monkeypatch):
    """Rejecting via Telegram should delegate to ApprovalService.reject (audit logged)."""
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")

    product = Product(name="P", slug="tg-int2", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Telegram Reject Test", preview="", status=ApprovalStatus.PENDING,
        requested_by_agent="test",
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    result = await _process_approval_decision(
        db_session, str(approval.id), "rejected", mock_client
    )
    assert result["action"] == "rejected"

    import sqlalchemy as sa
    audit = (await db_session.execute(
        sa.select(AuditLog).where(AuditLog.event_type == "approval.rejected")
    )).scalars().all()
    assert len(audit) == 1


@pytest.mark.asyncio
async def test_process_decision_not_found(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    mock_client = AsyncMock(spec=TelegramClient)
    result = await _process_approval_decision(
        db_session, "00000000-0000-0000-0000-000000000000", "approved", mock_client
    )
    assert result["action"] == "not_found"


@pytest.mark.asyncio
async def test_process_decision_already_decided(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")

    product = Product(name="P", slug="tg-int3", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Already", preview="", status=ApprovalStatus.APPROVED,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    result = await _process_approval_decision(
        db_session, str(approval.id), "approved", mock_client
    )
    assert result["action"] == "already_decided"
