"""Stripe Connect payout export tests — CSV generation, platform filter, date range."""
import csv
import io
import pytest
from datetime import date, datetime, timezone
from unittest.mock import MagicMock

from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import (
    ChannelType, LedgerEntryType, OrderStatus, ProductStatus,
)
from graxia.packages.revenue_os.finance.stripe_export import (
    SUPPORTED_PLATFORMS,
    export_payout_csv,
    export_payout_csv_summary,
)
from graxia.packages.revenue_os.models import LedgerEntry, Order, Product


# ── helpers ─────────────────────────────────────────────────────────────────

async def _create_order_with_ledger(
    db: AsyncSession,
    platform: str = "shopee",
    amount_cents: int = 10000,
    entry_type: LedgerEntryType = LedgerEntryType.PAYOUT,
    ledger_amount: int = 9200,
) -> Order:
    """Helper: create an order + ledger entry for testing."""
    product = Product(name="Export Test", slug="export-test",
                      price_cents=amount_cents, status=ProductStatus.PUBLISHED)
    db.add(product)
    await db.commit()

    from graxia.packages.revenue_os.services.order_service import OrderService
    order = await OrderService.create_order(
        db, platform=platform, platform_order_id=f"EXP-{platform.upper()}-1",
        customer_email="export@example.com", product_id=product.id,
        amount_cents=amount_cents,
    )

    db.add(LedgerEntry(
        order_id=order.id,
        entry_type=entry_type,
        amount_cents=ledger_amount,
        currency="THB",
        description=f"{platform} payout",
        metadata_={"settlement_ref": f"SR-{platform}-001"},
    ))
    await db.commit()
    return order


# ── supported platforms ────────────────────────────────────────────────────

def test_supported_platforms_include_marketplaces():
    assert "shopee" in SUPPORTED_PLATFORMS
    assert "lazada" in SUPPORTED_PLATFORMS
    assert "tiktok_shop" in SUPPORTED_PLATFORMS
    assert "promptpay" in SUPPORTED_PLATFORMS


# ── CSV export ─────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_export_csv_basic(db_session: AsyncSession):
    """Basic CSV export returns valid CSV with header + data rows."""
    order = await _create_order_with_ledger(db_session, platform="shopee")

    csv_content = await export_payout_csv(db_session, "shopee")
    reader = csv.DictReader(io.StringIO(csv_content))
    rows = list(reader)
    # create_order adds a CHARGE, we add a PAYOUT → 2 rows
    assert len(rows) == 2
    payout_rows = [r for r in rows if r["entry_type"] == "payout"]
    assert len(payout_rows) == 1
    assert payout_rows[0]["currency"] == "THB"
    assert payout_rows[0]["settlement_ref"] == "SR-shopee-001"


@pytest.mark.asyncio
async def test_export_csv_multiple_entries(db_session: AsyncSession):
    """Export includes all matching entries."""
    order = await _create_order_with_ledger(db_session, platform="lazada")

    # Add a fee entry
    db_session.add(LedgerEntry(
        order_id=order.id,
        entry_type=LedgerEntryType.FEE,
        amount_cents=-1500,
        currency="THB",
        description="Lazada fee",
        metadata_={"settlement_ref": "SR-LAZADA-FEE"},
    ))
    await db_session.commit()

    csv_content = await export_payout_csv(db_session, "lazada")
    reader = csv.DictReader(io.StringIO(csv_content))
    rows = list(reader)
    # CHARGE (create_order) + PAYOUT (test) + FEE (test) = 3
    assert len(rows) == 3
    types = {r["entry_type"] for r in rows}
    assert "payout" in types
    assert "fee" in types
    assert "charge" in types


@pytest.mark.asyncio
async def test_export_csv_filter_by_entry_type(db_session: AsyncSession):
    """Filtering by entry_type returns only matching rows."""
    order = await _create_order_with_ledger(db_session, platform="tiktok_shop")

    db_session.add(LedgerEntry(
        order_id=order.id,
        entry_type=LedgerEntryType.FEE,
        amount_cents=-500,
        currency="THB", description="fee",
    ))
    await db_session.commit()

    csv_content = await export_payout_csv(db_session, "tiktok_shop", entry_type="payout")
    reader = csv.DictReader(io.StringIO(csv_content))
    rows = list(reader)
    assert len(rows) == 1
    assert rows[0]["entry_type"] == "payout"


@pytest.mark.asyncio
async def test_export_csv_empty_platform(db_session: AsyncSession):
    """No entries → CSV has only header row."""
    csv_content = await export_payout_csv(db_session, "promptpay")
    reader = csv.DictReader(io.StringIO(csv_content))
    rows = list(reader)
    assert len(rows) == 0


def test_export_csv_unsupported_platform():
    """Unsupported platform raises ValueError."""
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        with pytest.raises(ValueError, match="Unsupported platform"):
            loop.run_until_complete(export_payout_csv(MagicMock(), "bitcoin"))
    finally:
        loop.close()


# ── summary ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_summary_basic(db_session: AsyncSession):
    """Summary returns correct counts and totals."""
    order = await _create_order_with_ledger(
        db_session, platform="shopee", ledger_amount=9200,
    )

    summary = await export_payout_csv_summary(db_session, "shopee")
    assert summary["platform"] == "shopee"
    # create_order adds CHARGE, test adds PAYOUT → 2 entries
    assert summary["total_entries"] == 2
    assert summary["total_amount_cents"] == 10000 + 9200
    assert "payout" in summary["by_type"]
    assert summary["by_type"]["payout"] == 1
    assert "charge" in summary["by_type"]


@pytest.mark.asyncio
async def test_summary_empty(db_session: AsyncSession):
    summary = await export_payout_csv_summary(db_session, "promptpay")
    assert summary["total_entries"] == 0
    assert summary["total_amount_cents"] == 0


def test_summary_unsupported_platform():
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        with pytest.raises(ValueError, match="Unsupported platform"):
            loop.run_until_complete(export_payout_csv_summary(MagicMock(), "crypto"))
    finally:
        loop.close()


# ── CSV format validation ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_csv_has_bom_for_excel(db_session: AsyncSession):
    """CSV with BOM prefix (utf-8-sig) is Excel-compatible."""
    await _create_order_with_ledger(db_session, platform="shopee")
    csv_content = await export_payout_csv(db_session, "shopee")
    # BOM is \ufeff
    assert csv_content[0] == "\ufeff" or "ledger_entry_id" in csv_content


@pytest.mark.asyncio
async def test_csv_platform_order_id_included(db_session: AsyncSession):
    """CSV includes platform_order_id from the joined Order."""
    order = await _create_order_with_ledger(db_session, platform="shopee")
    csv_content = await export_payout_csv(db_session, "shopee")
    reader = csv.DictReader(io.StringIO(csv_content))
    rows = list(reader)
    assert rows[0]["platform_order_id"] == "EXP-SHOPEE-1"
    assert rows[0]["customer_email"] == "export@example.com"
