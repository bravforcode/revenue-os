"""Stripe Connect payout export — CSV from LedgerEntry records.

Generates CSV files from ledger entries filtered by platform and date range,
for marketplace partners to reconcile payouts against their bank deposits.

Supports export for: shopee, lazada, tiktok_shop, promptpay, stripe, manual.
Each row includes: order_id, entry_type, amount_cents, currency, description,
created_at, settlement_ref (from metadata).
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, date
from typing import Optional

import structlog
from sqlalchemy import select, and_
from sqlalchemy.ext.asyncio import AsyncSession

from ..enums import ChannelType, LedgerEntryType
from ..models import LedgerEntry, Order

logger = structlog.get_logger()

SUPPORTED_PLATFORMS = {
    ChannelType.SHOPEE.value,
    ChannelType.LAZADA.value,
    ChannelType.TIKTOK_SHOP.value,
    "promptpay",
    "stripe",
    "manual",
}


async def export_payout_csv(
    db: AsyncSession,
    platform: str,
    *,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    entry_type: Optional[str] = None,
) -> str:
    """Export ledger entries for a platform as a CSV string.

    Args:
        platform: Platform name (shopee, lazada, tiktok_shop, promptpay, stripe, manual).
        start_date: Inclusive start date filter (on created_at).
        end_date: Exclusive end date filter (on created_at). Use end of day for inclusive.
        entry_type: Optional filter by LedgerEntryType (e.g. "payout", "fee", "charge").

    Returns:
        CSV string with header row.
    """
    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError(
            f"Unsupported platform: {platform!r}; must be one of {sorted(SUPPORTED_PLATFORMS)}"
        )

    # Build query: join with Order to filter by platform
    query = (
        select(LedgerEntry, Order.platform_order_id, Order.customer_email)
        .join(Order, LedgerEntry.order_id == Order.id)
        .where(Order.platform == platform)
    )

    if start_date:
        query = query.where(LedgerEntry.created_at >= datetime.combine(start_date, datetime.min.time()))
    if end_date:
        # exclusive end → include full end_date by adding 1 day
        end_dt = datetime.combine(end_date, datetime.min.time())
        query = query.where(LedgerEntry.created_at < end_dt)
    if entry_type:
        try:
            et = LedgerEntryType(entry_type)
            query = query.where(LedgerEntry.entry_type == et)
        except ValueError:
            raise ValueError(f"Invalid entry_type: {entry_type!r}")

    query = query.order_by(LedgerEntry.created_at.asc())

    result = await db.execute(query)
    rows = result.all()

    # Build CSV
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "ledger_entry_id",
        "order_id",
        "platform_order_id",
        "customer_email",
        "entry_type",
        "amount_cents",
        "currency",
        "description",
        "settlement_ref",
        "created_at",
    ])

    for entry, platform_order_id, customer_email in rows:
        meta = entry.metadata_ or {}
        writer.writerow([
            str(entry.id),
            str(entry.order_id),
            platform_order_id or "",
            customer_email or "",
            entry.entry_type.value if hasattr(entry.entry_type, 'value') else str(entry.entry_type),
            entry.amount_cents,
            entry.currency,
            entry.description or "",
            meta.get("settlement_ref", ""),
            entry.created_at.isoformat() if entry.created_at else "",
        ])

    return output.getvalue()


async def export_payout_csv_summary(
    db: AsyncSession,
    platform: str,
    *,
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
) -> dict:
    """Return a summary of ledger entries for a platform (counts, totals).

    Useful for pre-export validation before downloading the full CSV.
    """
    if platform not in SUPPORTED_PLATFORMS:
        raise ValueError(
            f"Unsupported platform: {platform!r}; must be one of {sorted(SUPPORTED_PLATFORMS)}"
        )

    query = (
        select(LedgerEntry)
        .join(Order, LedgerEntry.order_id == Order.id)
        .where(Order.platform == platform)
    )

    if start_date:
        query = query.where(LedgerEntry.created_at >= datetime.combine(start_date, datetime.min.time()))
    if end_date:
        end_dt = datetime.combine(end_date, datetime.min.time())
        query = query.where(LedgerEntry.created_at < end_dt)

    result = await db.execute(query)
    entries = result.scalars().all()

    by_type: dict[str, int] = {}
    total_amount: int = 0
    for entry in entries:
        et = entry.entry_type.value if hasattr(entry.entry_type, 'value') else str(entry.entry_type)
        by_type[et] = by_type.get(et, 0) + 1
        total_amount += entry.amount_cents

    return {
        "platform": platform,
        "total_entries": len(entries),
        "by_type": by_type,
        "total_amount_cents": total_amount,
        "total_amount_display": f"{total_amount / 100:.2f}",
    }
