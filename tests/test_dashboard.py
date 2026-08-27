"""Dashboard API tests — aggregated stats endpoint."""
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import (
    ApprovalStatus, LedgerEntryType, OrderStatus, ProductStatus,
)
from graxia.packages.revenue_os.models import (
    Approval, LedgerEntry, Order, Product, WebhookEvent, AuditLog,
)
from graxia.packages.revenue_os.api.dashboard import (
    _promptpay_stats,
    _telegram_stats,
    _payout_stats,
    _order_stats,
    DashboardOverview,
    PromptPayStats,
    TelegramStats,
    PayoutStats,
    OrderStats,
)


async def _seed_data(db: AsyncSession):
    """Seed test data for dashboard stats."""
    product = Product(name="Dash Product", slug="dash-prod", price_cents=5000,
                      status=ProductStatus.PUBLISHED)
    db.add(product)
    await db.commit()

    # Order (PROCESSING)
    from graxia.packages.revenue_os.services.order_service import OrderService
    order = await OrderService.create_order(
        db, platform="promptpay", platform_order_id="DASH-001",
        customer_email="dash@example.com", product_id=product.id,
        amount_cents=5000,
    )

    # WebhookEvent for PromptPay
    db.add(WebhookEvent(
        provider="promptpay", event_id="cb-dash-1",
        event_type="payment_confirmed", payload={},
        processed=True, platform="promptpay", platform_event_id="cb-dash-1",
    ))
    db.add(WebhookEvent(
        provider="promptpay", event_id="cb-dash-unmatched",
        event_type="payment_confirmed", payload={},
        processed=False, processing_error="no_matching_order",
        retry_count=1, platform="promptpay", platform_event_id="cb-dash-unmatched",
    ))
    db.add(WebhookEvent(
        provider="promptpay", event_id="cb-dash-review",
        event_type="payment_confirmed", payload={},
        processed=False, processing_error="exhausted_3_retries_needs_manual_review",
        retry_count=3, platform="promptpay", platform_event_id="cb-dash-review",
    ))

    # Audit logs for Telegram
    db.add(AuditLog(
        event_type="approval.approved", message="Approval approved via Telegram",
    ))
    db.add(AuditLog(
        event_type="approval.rejected", message="Approval rejected via Telegram",
    ))

    # Pending approval
    db.add(Approval(
        object_type="content_post", object_id=order.id,
        title="Dash Approval", status=ApprovalStatus.PENDING,
    ))

    # Payout + fee entries
    db.add(LedgerEntry(
        order_id=order.id, entry_type=LedgerEntryType.PAYOUT,
        amount_cents=4500, currency="THB", description="payout",
    ))
    db.add(LedgerEntry(
        order_id=order.id, entry_type=LedgerEntryType.FEE,
        amount_cents=-500, currency="THB", description="fee",
    ))

    await db.commit()
    return order


@pytest.mark.asyncio
async def test_promptpay_stats(db_session: AsyncSession):
    order = await _seed_data(db_session)
    stats = await _promptpay_stats(db_session, None, None)
    assert stats.total_callbacks == 3
    assert stats.successful == 1
    assert stats.unmatched == 2
    assert stats.pending_manual_review == 1


@pytest.mark.asyncio
async def test_telegram_stats(db_session: AsyncSession):
    await _seed_data(db_session)
    stats = await _telegram_stats(db_session, None, None)
    assert stats.approved == 1
    assert stats.rejected == 1
    assert stats.pending >= 1


@pytest.mark.asyncio
async def test_payout_stats(db_session: AsyncSession):
    await _seed_data(db_session)
    stats = await _payout_stats(db_session, None, None)
    assert stats.total_entries == 2
    assert stats.total_payout_cents == 4500
    assert stats.total_fee_cents == 500
    assert "promptpay" in stats.by_platform


@pytest.mark.asyncio
async def test_order_stats(db_session: AsyncSession):
    await _seed_data(db_session)
    stats = await _order_stats(db_session, None, None)
    assert stats.total_orders >= 1
    assert stats.processing >= 1


@pytest.mark.asyncio
async def test_dashboard_overview_model():
    """Verify the Pydantic models are valid."""
    overview = DashboardOverview(
        promptpay=PromptPayStats(total_callbacks=1),
        telegram=TelegramStats(approved=1),
        payouts=PayoutStats(total_entries=1),
        orders=OrderStats(total_orders=1),
        generated_at="2026-08-28T00:00:00Z",
    )
    assert overview.promptpay.total_callbacks == 1
    assert overview.telegram.approved == 1
