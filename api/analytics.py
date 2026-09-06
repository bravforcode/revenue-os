"""
Revenue OS — Analytics API
Revenue metrics, dashboards, and reports
"""
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import Date, and_, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..db import get_db
from ..enums import OrderStatus
from ..models import Customer, Order

router = APIRouter()


# ── Schemas ──


class RevenueMetrics(BaseModel):
    period: str
    total_revenue: float
    total_orders: int
    average_order_value: float
    unique_customers: int
    conversion_rate: float | None = None
    refund_rate: float
    refund_amount: float
    net_revenue: float

class DailyRevenue(BaseModel):
    date: str
    revenue: float
    orders: int

class RevenueTrend(BaseModel):
    period: str
    current_revenue: float
    previous_revenue: float
    change_percent: float
    trend: str  # "up", "down", "flat"

class TopProduct(BaseModel):
    product_id: str
    product_name: str
    quantity_sold: int
    revenue: float

class DashboardSummary(BaseModel):
    today: RevenueMetrics
    this_week: RevenueMetrics
    this_month: RevenueMetrics
    trend: RevenueTrend
    top_products: list[TopProduct]

# ── Endpoints ──

@router.get("/dashboard", response_model=DashboardSummary)
async def get_dashboard_summary(
    db: AsyncSession = Depends(get_db)
):
    """Get full dashboard summary"""
    today = datetime.utcnow().date()

    # Simplified metrics (would query real data in production)
    today_metrics = RevenueMetrics(
        period=today.isoformat(),
        total_revenue=0.0,
        total_orders=0,
        average_order_value=0.0,
        unique_customers=0,
        refund_rate=0.0,
        refund_amount=0.0,
        net_revenue=0.0
    )

    return DashboardSummary(
        today=today_metrics,
        this_week=today_metrics,
        this_month=today_metrics,
        trend=RevenueTrend(
            period="month",
            current_revenue=0.0,
            previous_revenue=0.0,
            change_percent=0.0,
            trend="flat"
        ),
        top_products=[]
    )


@router.get("/revenue/daily")
async def get_daily_revenue(
    start_date: datetime = Query(...),
    end_date: datetime = Query(...),
    db: AsyncSession = Depends(get_db)
):
    """Get daily revenue breakdown.

    NOTE (real-data audit): the previous form summed
    `Order.total_amount`, a column that does not exist (the model
    stores `amount_cents`), and filtered on `OrderStatus.COMPLETED`,
    which is not a member of the enum — every call 500'd. Revenue
    mirrors api/dashboard.py:_order_stats: PAID orders' amount_cents.
    """
    # Query daily aggregations
    query = (
        select(
            cast(Order.created_at, Date).label("date"),
            func.sum(Order.amount_cents).label("revenue_cents"),
            func.count(Order.id).label("orders")
        )
        .where(
            and_(
                Order.created_at >= start_date,
                Order.created_at <= end_date,
                Order.status == OrderStatus.PAID
            )
        )
        .group_by(cast(Order.created_at, Date))
        .order_by("date")
    )

    result = await db.execute(query)
    rows = result.fetchall()

    return [
        {
            "date": str(row.date),
            "revenue": float(row.revenue_cents or 0) / 100,
            "orders": row.orders
        }
        for row in rows
    ]


@router.get("/metrics")
async def get_revenue_metrics(
    start_date: datetime = Query(...),
    end_date: datetime = Query(...),
    db: AsyncSession = Depends(get_db)
):
    """Get comprehensive revenue metrics for period.

    NOTE (real-data audit): same total_amount/COMPLETED fix as
    /revenue/daily. All money math is in cents; converted to display
    units at the boundary.
    """

    # Total revenue (PAID orders only — mirrors _order_stats)
    revenue_query = (
        select(func.coalesce(func.sum(Order.amount_cents), 0))
        .where(
            and_(
                Order.created_at >= start_date,
                Order.created_at <= end_date,
                Order.status == OrderStatus.PAID
            )
        )
    )
    revenue_result = await db.execute(revenue_query)
    total_revenue_cents = revenue_result.scalar() or 0
    total_revenue = float(total_revenue_cents) / 100

    # Total orders
    orders_query = (
        select(func.count(Order.id))
        .where(
            and_(
                Order.created_at >= start_date,
                Order.created_at <= end_date
            )
        )
    )
    orders_result = await db.execute(orders_query)
    total_orders = orders_result.scalar() or 0

    # Refunds
    refund_query = (
        select(func.coalesce(func.sum(Order.amount_cents), 0))
        .where(
            and_(
                Order.created_at >= start_date,
                Order.created_at <= end_date,
                Order.status == OrderStatus.REFUNDED
            )
        )
    )
    refund_result = await db.execute(refund_query)
    refund_amount = float(refund_result.scalar() or 0) / 100

    return {
        "period": {
            "start": start_date.isoformat(),
            "end": end_date.isoformat()
        },
        "total_revenue": total_revenue,
        "total_orders": total_orders,
        "average_order_value": total_revenue / total_orders if total_orders > 0 else 0,
        "refund_amount": refund_amount,
        "refund_rate": refund_amount / total_revenue if total_revenue > 0 else 0,
        "net_revenue": total_revenue - refund_amount
    }


@router.get("/revenue")
async def get_revenue_summary(
    days: int = Query(30, ge=1, le=365, description="Lookback window in days"),
    db: AsyncSession = Depends(get_db),
):
    """Revenue summary for the dashboard Analytics page.

    Returns all-time totals plus a per-day series over the lookback
    window. Shape: {total_revenue, conversion_rate, average_order_value,
    total_orders, paid_orders, daily: [{date, revenue, orders}]}.
    Money is in display units (THB); conversion_rate is paid/total.
    """
    from datetime import timedelta

    # Orders store tz-aware created_at; compare in UTC.
    start = datetime.now(UTC) - timedelta(days=days)

    total_orders = await db.scalar(select(func.count(Order.id))) or 0
    paid_orders = await db.scalar(
        select(func.count(Order.id)).where(Order.status == OrderStatus.PAID)
    ) or 0
    revenue_cents = await db.scalar(
        select(func.coalesce(func.sum(Order.amount_cents), 0)).where(
            Order.status == OrderStatus.PAID
        )
    ) or 0
    total_revenue = float(revenue_cents) / 100

    rows = (await db.execute(
        select(
            cast(Order.created_at, Date).label("date"),
            func.sum(Order.amount_cents).label("revenue_cents"),
            func.count(Order.id).label("orders"),
        )
        .where(
            and_(
                Order.created_at >= start,
                Order.status == OrderStatus.PAID,
            )
        )
        .group_by(cast(Order.created_at, Date))
        .order_by("date")
    )).fetchall()

    return {
        "total_revenue": total_revenue,
        "conversion_rate": (paid_orders / total_orders) if total_orders else 0.0,
        "average_order_value": (total_revenue / paid_orders) if paid_orders else 0.0,
        "total_orders": total_orders,
        "paid_orders": paid_orders,
        "window_days": days,
        "daily": [
            {
                "date": str(r.date),
                "revenue": float(r.revenue_cents or 0) / 100,
                "orders": r.orders,
            }
            for r in rows
        ],
    }


@router.get("/reports/monthly")
async def get_monthly_report(
    year: int = Query(..., ge=2020, le=2030),
    month: int = Query(..., ge=1, le=12),
    db: AsyncSession = Depends(get_db)
):
    """Get monthly revenue report — computed from real orders.

    NOTE (real-data audit): the previous form returned hardcoded
    zeros ("Would calculate real metrics here"). Now aggregates the
    requested calendar month: PAID revenue, order counts, new
    customers (first_purchase_at in month), refund rate, and top 5
    products by revenue.
    """

    start = datetime(year, month, 1, tzinfo=UTC)
    if month == 12:
        end = datetime(year + 1, 1, 1, tzinfo=UTC)
    else:
        end = datetime(year, month + 1, 1, tzinfo=UTC)

    in_month = and_(Order.created_at >= start, Order.created_at < end)
    revenue_cents = await db.scalar(
        select(func.coalesce(func.sum(Order.amount_cents), 0)).where(
            and_(in_month, Order.status == OrderStatus.PAID)
        )
    ) or 0
    total_orders = await db.scalar(
        select(func.count(Order.id)).where(in_month)
    ) or 0
    paid_orders = await db.scalar(
        select(func.count(Order.id)).where(
            and_(in_month, Order.status == OrderStatus.PAID)
        )
    ) or 0
    refund_cents = await db.scalar(
        select(func.coalesce(func.sum(Order.amount_cents), 0)).where(
            and_(in_month, Order.status == OrderStatus.REFUNDED)
        )
    ) or 0
    new_customers = await db.scalar(
        select(func.count(Customer.id)).where(
            and_(
                Customer.first_purchase_at.is_not(None),
                Customer.first_purchase_at >= start,
                Customer.first_purchase_at < end,
            )
        )
    ) or 0

    top_rows = (await db.execute(
        select(
            Order.product_id,
            func.sum(Order.amount_cents).label("revenue_cents"),
            func.count(Order.id).label("orders"),
        )
        .where(and_(in_month, Order.status == OrderStatus.PAID))
        .group_by(Order.product_id)
        .order_by(func.sum(Order.amount_cents).desc())
        .limit(5)
    )).fetchall()

    total_revenue = float(revenue_cents) / 100
    return {
        "year": year,
        "month": month,
        "total_revenue": total_revenue,
        "total_orders": total_orders,
        "paid_orders": paid_orders,
        "new_customers": new_customers,
        "refund_amount": float(refund_cents) / 100,
        "refund_rate": (float(refund_cents) / revenue_cents) if revenue_cents else 0.0,
        "average_order_value": (total_revenue / paid_orders) if paid_orders else 0.0,
        "top_products": [
            {
                "product_id": str(r.product_id) if r.product_id else None,
                "revenue": float(r.revenue_cents or 0) / 100,
                "orders": r.orders,
            }
            for r in top_rows
        ],
    }
