"""CEO dashboard API — aggregated stats for PromptPay, Telegram, and payouts.

GET /api/dashboard/overview — single endpoint returning all key metrics.
"""
from __future__ import annotations

from datetime import date, datetime

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..enums import (
    ApprovalStatus,
    LedgerEntryType,
    OrderStatus,
)
from ..models import Approval, LedgerEntry, Order, WebhookEvent

router = APIRouter()


class PromptPayStats(BaseModel):
    total_callbacks: int = 0
    successful: int = 0
    failed: int = 0
    unmatched: int = 0
    total_revenue_cents: int = 0
    pending_manual_review: int = 0


class TelegramStats(BaseModel):
    total_approvals_sent: int = 0
    approved: int = 0
    rejected: int = 0
    pending: int = 0
    already_decided: int = 0


class PayoutStats(BaseModel):
    total_entries: int = 0
    total_payout_cents: int = 0
    total_fee_cents: int = 0
    by_platform: dict[str, dict] = Field(default_factory=dict)


class OrderStats(BaseModel):
    total_orders: int = 0
    pending: int = 0
    paid: int = 0
    processing: int = 0
    fulfilled: int = 0
    total_revenue_cents: int = 0


class DashboardOverview(BaseModel):
    promptpay: PromptPayStats
    telegram: TelegramStats
    payouts: PayoutStats
    orders: OrderStats
    generated_at: str


@router.get("/dashboard/overview", response_model=DashboardOverview)
async def dashboard_overview(
    request: Request,
    start_date: date | None = Query(None, description="Start date (inclusive)"),
    end_date: date | None = Query(None, description="End date (exclusive)"),
):
    """Get aggregated dashboard stats across PromptPay, Telegram, and payouts.

    All metrics are filtered by the optional date range (defaults to all-time).
    """
    # NOTE: uses get_db_session() directly (not request.state.db_session —
    # no middleware sets that attribute, so the old form 500'd with
    # AttributeError on every call).
    from ..db import get_db_session

    async with get_db_session() as db:
        pp = await _promptpay_stats(db, start_date, end_date)
        tg = await _telegram_stats(db, start_date, end_date)
        po = await _payout_stats(db, start_date, end_date)
        ords = await _order_stats(db, start_date, end_date)

    return DashboardOverview(
        promptpay=pp,
        telegram=tg,
        payouts=po,
        orders=ords,
        generated_at=datetime.utcnow().isoformat() + "Z",
    )


def _date_filters(start_date, end_date):
    """Build date filter clauses."""
    filters = []
    if start_date:
        filters.append(LedgerEntry.created_at >= datetime.combine(start_date, datetime.min.time()))
    if end_date:
        filters.append(LedgerEntry.created_at < datetime.combine(end_date, datetime.min.time()))
    return filters


async def _promptpay_stats(db: AsyncSession, start_date, end_date) -> PromptPayStats:
    """PromptPay callback stats from WebhookEvents."""
    base = [WebhookEvent.provider == "promptpay"]
    if start_date:
        base.append(WebhookEvent.created_at >= datetime.combine(start_date, datetime.min.time()))
    if end_date:
        base.append(WebhookEvent.created_at < datetime.combine(end_date, datetime.min.time()))

    total = await db.scalar(
        select(func.count(WebhookEvent.id)).where(and_(*base))
    ) or 0

    successful = await db.scalar(
        select(func.count(WebhookEvent.id)).where(and_(*base, WebhookEvent.processed == True))  # noqa: E712
    ) or 0

    unmatched = await db.scalar(
        select(func.count(WebhookEvent.id)).where(and_(
            *base,
            WebhookEvent.processing_error.isnot(None),
            WebhookEvent.processed == False,  # noqa: E712
        ))
    ) or 0

    pending_review = await db.scalar(
        select(func.count(WebhookEvent.id)).where(and_(
            *base,
            WebhookEvent.processing_error.like("%needs_manual_review%"),
        ))
    ) or 0

    # Revenue from PromptPay CHARGE entries
    revenue_filters = [
        Order.platform == "promptpay",
        LedgerEntry.entry_type == LedgerEntryType.CHARGE,
    ]
    if start_date:
        revenue_filters.append(LedgerEntry.created_at >= datetime.combine(start_date, datetime.min.time()))
    if end_date:
        revenue_filters.append(LedgerEntry.created_at < datetime.combine(end_date, datetime.min.time()))

    revenue = await db.scalar(
        select(func.coalesce(func.sum(LedgerEntry.amount_cents), 0))
        .join(Order, LedgerEntry.order_id == Order.id)
        .where(and_(*revenue_filters))
    ) or 0

    return PromptPayStats(
        total_callbacks=total,
        successful=successful,
        failed=total - successful,
        unmatched=unmatched,
        total_revenue_cents=revenue,
        pending_manual_review=pending_review,
    )


async def _telegram_stats(db: AsyncSession, start_date, end_date) -> TelegramStats:
    """Telegram approval stats from AuditLogs."""
    base_filters = [Approval.status.in_([
        ApprovalStatus.APPROVED, ApprovalStatus.REJECTED, ApprovalStatus.PENDING,
    ])]
    if start_date:
        base_filters.append(Approval.created_at >= datetime.combine(start_date, datetime.min.time()))
    if end_date:
        base_filters.append(Approval.created_at < datetime.combine(end_date, datetime.min.time()))

    pending = await db.scalar(
        select(func.count(Approval.id)).where(and_(
            *base_filters,
            Approval.status == ApprovalStatus.PENDING,
        ))
    ) or 0

    # Count Telegram-specific approvals from AuditLog
    from ..models import AuditLog
    approved = await db.scalar(
        select(func.count(AuditLog.id)).where(and_(
            AuditLog.event_type == "approval.approved",
            AuditLog.message.contains("Telegram"),
        ))
    ) or 0

    rejected = await db.scalar(
        select(func.count(AuditLog.id)).where(and_(
            AuditLog.event_type == "approval.rejected",
            AuditLog.message.contains("Telegram"),
        ))
    ) or 0

    return TelegramStats(
        total_approvals_sent=approved + rejected,
        approved=approved,
        rejected=rejected,
        pending=pending,
    )


async def _payout_stats(db: AsyncSession, start_date, end_date) -> PayoutStats:
    """Payout stats aggregated by platform."""
    date_filters = _date_filters(start_date, end_date)

    # Get all payout/fee entries grouped by platform
    query = (
        select(
            Order.platform,
            LedgerEntry.entry_type,
            func.count(LedgerEntry.id),
            func.coalesce(func.sum(LedgerEntry.amount_cents), 0),
        )
        .join(Order, LedgerEntry.order_id == Order.id)
        .where(LedgerEntry.entry_type.in_([LedgerEntryType.PAYOUT, LedgerEntryType.FEE]))
    )
    if date_filters:
        query = query.where(and_(*date_filters))
    query = query.group_by(Order.platform, LedgerEntry.entry_type)

    result = await db.execute(query)
    rows = result.all()

    by_platform: dict[str, dict] = {}
    total_payout = 0
    total_fee = 0
    total_entries = 0

    for platform, entry_type, count, amount in rows:
        if platform not in by_platform:
            by_platform[platform] = {"entries": 0, "payout_cents": 0, "fee_cents": 0}
        by_platform[platform]["entries"] += count
        total_entries += count
        if entry_type == LedgerEntryType.PAYOUT:
            by_platform[platform]["payout_cents"] += amount
            total_payout += amount
        elif entry_type == LedgerEntryType.FEE:
            by_platform[platform]["fee_cents"] += abs(amount)
            total_fee += abs(amount)

    return PayoutStats(
        total_entries=total_entries,
        total_payout_cents=total_payout,
        total_fee_cents=total_fee,
        by_platform=by_platform,
    )


async def _order_stats(db: AsyncSession, start_date, end_date) -> OrderStats:
    """Order stats by status."""
    base_filters = []
    if start_date:
        base_filters.append(Order.created_at >= datetime.combine(start_date, datetime.min.time()))
    if end_date:
        base_filters.append(Order.created_at < datetime.combine(end_date, datetime.min.time()))

    total = await db.scalar(
        select(func.count(Order.id)).where(and_(*base_filters)) if base_filters
        else select(func.count(Order.id))
    ) or 0

    status_counts = {}
    for status in OrderStatus:
        f = [Order.status == status] + base_filters
        count = await db.scalar(select(func.count(Order.id)).where(and_(*f))) or 0
        status_counts[status] = count

    revenue = await db.scalar(
        select(func.coalesce(func.sum(Order.amount_cents), 0)).where(and_(
            Order.status == OrderStatus.PAID,
            *base_filters,
        ))
    ) or 0

    return OrderStats(
        total_orders=total,
        pending=status_counts.get(OrderStatus.PENDING, 0),
        paid=status_counts.get(OrderStatus.PAID, 0),
        processing=status_counts.get(OrderStatus.PROCESSING, 0),
        fulfilled=status_counts.get(OrderStatus.FULFILLED, 0),
        total_revenue_cents=revenue,
    )
