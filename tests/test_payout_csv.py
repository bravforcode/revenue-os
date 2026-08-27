"""Payout CSV import tests — CSV parsing, multi-platform, idempotent reconcile."""
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import ChannelType, LedgerEntryType, ProductStatus
from graxia.packages.revenue_os.finance.payout_csv import (
    _parse_cents,
    _strip_bom,
    import_payout_csv,
    parse_payout_csv,
)
from graxia.packages.revenue_os.finance.payout_recon import reconcile_payouts
from graxia.packages.revenue_os.models import LedgerEntry, Order, Product


# ── CSV parsing helpers ─────────────────────────────────────────────────────

def test_parse_cents_basic():
    assert _parse_cents("1,234.56") == 123456
    assert _parse_cents("1234.56") == 123456
    assert _parse_cents("100") == 10000
    assert _parse_cents("0.50") == 50
    assert _parse_cents("-") == 0
    assert _parse_cents("") == 0


def test_parse_cents_negative():
    assert _parse_cents("-100.00") == -10000


def test_strip_bom():
    assert _strip_bom("\ufeffabc") == "abc"
    assert _strip_bom("abc") == "abc"


# ── Shopee CSV ──────────────────────────────────────────────────────────────

SHOPEE_CSV = """\
Order ID,Payout Amount,Fee Amount,Currency,Settlement Ref,Settlement Date
SO-001,92.07,6.93,MYR,SH-REF-001,2024-01-15
SO-002,199.90,14.99,MYR,SH-REF-002,2024-01-16
SO-003,50.00,3.75,THB,SH-REF-003,2024-01-17
"""

def test_shopee_csv_parse():
    rows = parse_payout_csv(SHOPEE_CSV, "shopee")
    assert len(rows) == 3
    r = rows[0]
    assert r["order_id"] == "SO-001"
    assert r["payout_cents"] == 9207
    assert r["fee_cents"] == 693
    assert r["currency"] == "MYR"
    assert r["ref"] == "SH-REF-001"


def test_shopee_csv_aliases():
    """Column aliases (lowercase/snake_case) also work."""
    csv = "order_sn,net_amount,service_fee,currency_code,transfer_id,payout_date\n" \
          "SO-ALT,10.00,1.00,THB,T-1,2024-01-01\n"
    rows = parse_payout_csv(csv, "shopee")
    assert len(rows) == 1
    assert rows[0]["order_id"] == "SO-ALT"
    assert rows[0]["payout_cents"] == 1000


# ── Lazada CSV ──────────────────────────────────────────────────────────────

LAZADA_CSV = """\
Order Number,Payout,Fee,Currency,Disbursement ID,Date
LZ-101,250.00,15.00,THB,DISB-001,2024-02-01
LZ-102,75.50,4.53,THB,DISB-002,2024-02-02
"""

def test_lazada_csv_parse():
    rows = parse_payout_csv(LAZADA_CSV, "lazada")
    assert len(rows) == 2
    assert rows[0]["order_id"] == "LZ-101"
    assert rows[0]["payout_cents"] == 25000
    assert rows[0]["fee_cents"] == 1500
    assert rows[0]["ref"] == "DISB-001"


# ── TikTok CSV ──────────────────────────────────────────────────────────────

TIKTOK_CSV = """\
Order ID,Net Amount,Service Fee,Currency,Transfer ID,Payout Date
TT-201,320.00,25.60,THB,TRF-001,2024-03-01
TT-202,88.80,7.10,THB,TRF-002,2024-03-02
"""

def test_tiktok_csv_parse():
    rows = parse_payout_csv(TIKTOK_CSV, "tiktok_shop")
    assert len(rows) == 2
    assert rows[0]["order_id"] == "TT-201"
    assert rows[0]["payout_cents"] == 32000
    assert rows[0]["fee_cents"] == 2560


# ── error cases ─────────────────────────────────────────────────────────────

def test_unsupported_platform_raises():
    with pytest.raises(ValueError, match="Unsupported payout CSV platform"):
        parse_payout_csv("a,b\n1,2", "stripe")


def test_missing_required_columns_raises():
    csv = "foo,bar\n1,2\n"
    with pytest.raises(ValueError, match="missing required columns"):
        parse_payout_csv(csv, "shopee")


def test_empty_csv_returns_empty():
    assert parse_payout_csv("", "shopee") == []


def test_bom_prefixed_csv():
    csv = "\ufeffOrder ID,Payout Amount\nSO-1,10.00\n"
    rows = parse_payout_csv(csv, "shopee")
    assert len(rows) == 1
    assert rows[0]["order_id"] == "SO-1"


# ── DB integration ──────────────────────────────────────────────────────────

async def _order(db_session: AsyncSession, platform="shopee", oid="o1", amount=9900) -> Order:
    product = Product(name="Test Product", slug="test-product",
                      price_cents=9900, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.commit()
    from graxia.packages.revenue_os.services.order_service import OrderService
    return await OrderService.create_order(
        db_session, platform=platform, platform_order_id=oid,
        customer_email="c@example.com", product_id=product.id, amount_cents=amount,
    )


@pytest.mark.asyncio
async def test_import_payout_csv_reconciles(db_session: AsyncSession):
    order = await _order(db_session)
    csv = "Order ID,Payout Amount,Fee Amount,Currency,Settlement Ref\n" \
          "o1,92.07,6.93,MYR,SH-DB-001\n"
    result = await import_payout_csv(db_session, "shopee", csv)
    assert result["created"] == 1
    entries = (await db_session.execute(
        select(LedgerEntry).where(LedgerEntry.order_id == order.id)
    )).scalars().all()
    recon = [e for e in entries if e.entry_type in (LedgerEntryType.FEE, LedgerEntryType.PAYOUT)]
    assert len(recon) == 2


@pytest.mark.asyncio
async def test_import_payout_csv_unknown_order_skipped(db_session: AsyncSession):
    csv = "Order ID,Payout Amount,Fee Amount,Currency,Settlement Ref\n" \
          "no-such,100.00,0.00,THB,REF-X\n"
    result = await import_payout_csv(db_session, "shopee", csv)
    assert result["created"] == 0
    assert result["skipped"] == 1


# ── multi-column alias parsing ──────────────────────────────────────────────

def test_tiktok_csv_variants():
    """TikTok Shop CSVs vary by region — all recognized alias combos."""
    csv1 = "order_id,net_amount,service_fee,currency_code,transfer_id,payout_date\nAA,10.00,1.00,THB,T1,2024-01-01\n"
    csv2 = "Order ID,Net Amount,Service Fee,Currency,Transfer ID,Payout Date\nBB,20.00,2.00,THB,T2,2024-01-02\n"
    rows1 = parse_payout_csv(csv1, "tiktok_shop")
    rows2 = parse_payout_csv(csv2, "tiktok_shop")
    assert rows1[0]["order_id"] == "AA"
    assert rows2[0]["order_id"] == "BB"
    assert rows2[0]["payout_cents"] == 2000
