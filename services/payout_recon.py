"""
Product B: Payout + VAT Guard for Thai ecom sellers
Reuses Order + LedgerEntry (append-only HR_04) + Email outbox + automation_locks

Beats:
- daily payout reconciliation (Shopee/Lazada/TikTok → ledger entries)
- VAT threshold watch (30-day alert before 1.8M baht)

NO live Shopee/Lazada/TikTok API keys — use platform auth stubs.
Real reconciliation reads CSV uploads OR channel_order table.
"""
from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID
import csv
import io
import structlog

from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Order, LedgerEntry, EmailOutbox
from ..enums import LedgerEntryType, EmailStatus, OrderStatus
from ..core.db_ops import atomic_operation, acquire_automation_lock
from ..core.thai_tax import (
    calc_wht_vat, estimate_ytd_revenue_cents, days_to_vat_threshold,
    VAT_THRESHOLD_BAHT, WHT_SERVICE,
)
from ..services.email_service import EmailService

logger = structlog.get_logger()


class PayoutReconciliationService:
    """
    Reconcile marketplace payouts against order ledger.
    Flags mismatches and writes append-only LedgerEntry ADJUSTMENT rows.
    """

    @staticmethod
    async def import_payout_csv(
        db: AsyncSession,
        platform: str,
        csv_text: str,
        seller_email: str,
    ) -> dict:
        """
        Import a payout CSV. Each row: order_id, gross_cents, fee_cents, shipping_subsidy_cents, net_cents.
        Creates ADJUSTMENT ledger entries where net != expected.
        Returns summary dict.
        """
        reader = csv.DictReader(io.StringIO(csv_text))
        matched = 0
        mismatches = 0
        total_adjustment_cents = 0
        async with acquire_automation_lock(db, f"payout_recon_{platform}_{datetime.utcnow().strftime('%Y%m%d')}", ttl_seconds=600) as got:
            if not got:
                return {"skipped": True, "reason": "lock held"}
            for row in reader:
                try:
                    order_id = UUID(row["order_id"])
                    expected_net = int(row["net_cents"])
                    gross = int(row.get("gross_cents", expected_net))
                    fees = int(row.get("fee_cents", 0))
                    shipping = int(row.get("shipping_subsidy_cents", 0))
                except (KeyError, ValueError) as e:
                    logger.warning("payout_csv_row_invalid", row=row, error=str(e))
                    continue

                result = await db.execute(select(Order).where(Order.id == order_id))
                order = result.scalar_one_or_none()
                if not order:
                    continue
                expected = order.amount_cents - fees - shipping
                if abs(expected - expected_net) <= 1:  # 1 cent tolerance
                    matched += 1
                else:
                    diff = expected_net - expected
                    db.add(LedgerEntry(
                        order_id=order_id,
                        entry_type=LedgerEntryType.ADJUSTMENT,
                        amount_cents=abs(diff),
                        currency=order.currency,
                        description=f"Payout mismatch {platform}: expected {expected}, got {expected_net} (diff {diff})",
                        metadata_={
                            "platform": platform,
                            "expected_cents": expected,
                            "actual_cents": expected_net,
                            "diff_cents": diff,
                            "fees_cents": fees,
                            "shipping_subsidy_cents": shipping,
                        },
                    ))
                    mismatches += 1
                    total_adjustment_cents += abs(diff)
            await db.commit()

        summary = {
            "platform": platform,
            "matched": matched,
            "mismatches": mismatches,
            "total_adjustment_cents": total_adjustment_cents,
            "seller_email": seller_email,
        }
        if mismatches > 0:
            await _notify_mismatches(db, seller_email, summary)
        logger.info("payout_recon_done", **summary)
        return summary

    @staticmethod
    async def check_vat_threshold(db: AsyncSession, tenant_id: str) -> dict:
        """Estimate YTD revenue + days to 1.8M cliff. Send warning if ≤30 days.

        Phase 5+ fix (per deep review): the prior version filtered by
        Order.customer_email (the BUYER) as a proxy for "this seller's
        revenue", which silently returned the wrong dataset for any
        seller whose login email != their customers' emails (the
        common case). Order has no seller field; the right scope is
        tenant_id, which is the multi-tenant boundary the rest of the
        system uses (and which carries the same semantic: "everything
        in this tenant's accounting boundary").

        Phase 5+ fix (per deep review): the prior version computed
        `avg_30d = AVG(amount_cents) / 30` which is the AVERAGE order
        amount divided by 30, not a daily rate. The correct daily rate
        is `SUM(amount_cents over 30d) / 30`.
        """
        result = await db.execute(
            select(Order).where(
                Order.tenant_id == tenant_id,
                Order.status.in_(
                    (OrderStatus.PAID.value, OrderStatus.FULFILLED.value,
                     OrderStatus.PROCESSING.value, OrderStatus.REFUNDED.value)
                ),
                Order.created_at >= datetime.utcnow() - timedelta(days=365),
            )
        )
        orders = result.scalars().all()
        ytd = estimate_ytd_revenue_cents(orders, datetime.utcnow().year)
        threshold_cents = int(VAT_THRESHOLD_BAHT * 100)
        if ytd < threshold_cents // 10:  # <10% threshold
            return {"ytd_cents": ytd, "status": "ok", "days_remaining": None}
        if ytd >= threshold_cents:
            return {"ytd_cents": ytd, "status": "over_threshold", "days_remaining": 0, "warning": "VAT registration required within 30 days from crossing 1.8M"}
        # 30-day rolling SUM (not AVG) divided by 30 = daily rate
        result_sum = await db.execute(
            select(func.sum(Order.amount_cents)).where(
                Order.tenant_id == tenant_id,
                Order.status.in_(
                    (OrderStatus.PAID.value, OrderStatus.FULFILLED.value)
                ),
                Order.created_at >= datetime.utcnow() - timedelta(days=30),
            )
        )
        sum_30d = result_sum.scalar() or 0
        avg_daily = int(sum_30d) // 30
        days_left = days_to_vat_threshold(ytd, avg_daily)
        if days_left is not None and days_left <= 30:
            await _notify_vat_warning(db, tenant_id, ytd, days_left)
            return {"ytd_cents": ytd, "status": "warning", "days_remaining": days_left}
        return {"ytd_cents": ytd, "status": "ok", "days_remaining": days_left}

    @staticmethod
    async def daily_recon_sweep(db: AsyncSession) -> dict:
        """Beat: scan recent orders missing payout records. Stub for live channel integration."""
        async with acquire_automation_lock(db, "payout_recon_daily", ttl_seconds=900) as got:
            if not got:
                return {"skipped": "lock held"}
            # In production: query channel_order table for orders without payout_id
            # For now: log + return count
            result = await db.execute(
                select(func.count(Order.id)).where(
                    Order.status.in_(["paid", "fulfilled"]),
                    Order.created_at >= datetime.utcnow() - timedelta(days=7),
                )
            )
            count = result.scalar() or 0
            logger.info("payout_recon_sweep_done", orders_last_7d=count)
            return {"orders_7d": count}


async def _notify_mismatches(db: AsyncSession, seller_email: str, summary: dict):
    body = (
        f"Payout reconciliation alert ({summary['platform']}):\n\n"
        f"Matched: {summary['matched']}\n"
        f"Mismatches: {summary['mismatches']}\n"
        f"Total adjustment: {summary['total_adjustment_cents']} cents\n\n"
        f"Check your Seller Center for fee/shipping deductions that don't match ledger."
    )
    await EmailService.queue_email(
        db,
        to_email=seller_email,
        subject=f"[Payout Guard] {summary['mismatches']} mismatches on {summary['platform']}",
        body=body,
        email_key=f"payout_mismatch_{summary['platform']}_{datetime.utcnow().strftime('%Y%m%d')}",
    )


async def _notify_vat_warning(db: AsyncSession, tenant_id: str, ytd_cents: int, days_left: int):
    """Phase 7+: notify the tenant owner about VAT threshold proximity.

    Resolves the owner email via auth_service.get_tenant_owner_email.
    On miss (no tenant_owner membership, dev DB, missing seed data),
    fall back to the placeholder owner@<tenant_id> + emit a structlog
    warning so the operator can fix the missing membership.
    """
    import structlog
    from services import auth_service

    logger = structlog.get_logger()
    owner_email = auth_service.get_tenant_owner_email(tenant_id)
    if owner_email is None:
        owner_email = f"owner@{tenant_id}"
        logger.warning(
            "vat_warning.owner_email_fallback",
            tenant_id=tenant_id,
            reason="no tenant_owner membership in auth_service._memberships_db",
        )
    ytd_thb = ytd_cents / 100
    await EmailService.queue_email(
        db,
        to_email=owner_email,
        subject=f"[VAT Guard] Register within {days_left} days or pay 2-20% penalty",
        body=(
            f"YTD revenue: {ytd_thb:,.2f} THB\n"
            f"1.8M threshold reached in ~{days_left} days at current pace.\n\n"
            f"Per rd.go.th + PwC Tax Booklet 2024-25:\n"
            f"- Register VAT within 30 days from crossing threshold\n"
            f"- File ภ.พ.30 monthly + 7% VAT\n"
            f"- Failure: 2-20% penalty + 1.5%/month interest"
        ),
        email_key=f"vat_warning_{datetime.utcnow().strftime('%Y%m%d')}_{tenant_id}",
    )
