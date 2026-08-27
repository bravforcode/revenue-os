"""Payout CSV import task tests — lock, CSV dir, per-platform import."""
import os
import pytest
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.worker.tasks.payout_csv_import import (
    payout_csv_import_with_db,
    _csv_dir,
    DEFAULT_CSV_NAMES,
)
from graxia.packages.revenue_os.enums import ProductStatus
from graxia.packages.revenue_os.models import Product


def test_csv_dir_from_env(monkeypatch):
    monkeypatch.setenv("PAYOUT_CSV_DIR", "/tmp/test_csvs")
    assert _csv_dir() == Path("/tmp/test_csvs")


def test_csv_dir_default(monkeypatch):
    monkeypatch.delenv("PAYOUT_CSV_DIR", raising=False)
    assert _csv_dir() == Path("payout_csvs")


def test_default_csv_names():
    assert "shopee" in DEFAULT_CSV_NAMES
    assert "lazada" in DEFAULT_CSV_NAMES
    assert "tiktok_shop" in DEFAULT_CSV_NAMES


@pytest.mark.asyncio
async def test_payout_csv_import_no_dir(db_session: AsyncSession, monkeypatch):
    """When CSV dir doesn't exist, should return skipped."""
    monkeypatch.setenv("PAYOUT_CSV_DIR", "/nonexistent/path/that/does/not/exist")
    result = await payout_csv_import_with_db(db_session)
    assert result["skipped"] is True
    assert "csv_dir_not_found" in result["reason"]


@pytest.mark.asyncio
async def test_payout_csv_import_empty_dir(db_session: AsyncSession, monkeypatch):
    """When CSV dir exists but is empty, all platforms show file_not_found."""
    with tempfile.TemporaryDirectory() as tmpdir:
        monkeypatch.setenv("PAYOUT_CSV_DIR", tmpdir)
        result = await payout_csv_import_with_db(db_session)
        assert result["skipped"] is False
        # All 3 platforms have no CSV file → file_not_found
        for plat in ["shopee", "lazada", "tiktok_shop"]:
            assert result["platforms"][plat] == {"skipped": True, "reason": "file_not_found"}


@pytest.mark.asyncio
async def test_payout_csv_import_processes_file(db_session: AsyncSession, monkeypatch):
    """When a valid CSV file exists, should import it."""
    product = Product(name="Test Product", slug="test-product-csv",
                      price_cents=9900, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.commit()

    csv_content = "Order ID,Payout Amount,Fee Amount,Currency,Settlement Ref\n" \
                  "o-csv-1,92.07,6.93,MYR,SH-CSV-001\n"

    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "shopee_payouts.csv"
        csv_path.write_text(csv_content, encoding="utf-8")

        monkeypatch.setenv("PAYOUT_CSV_DIR", tmpdir)
        result = await payout_csv_import_with_db(db_session)

        assert result["skipped"] is False
        assert "shopee" in result["platforms"]
        # File should be moved to processed/
        assert not csv_path.exists()
        assert (Path(tmpdir) / "processed" / "shopee_payouts.csv").exists()


@pytest.mark.asyncio
async def test_payout_csv_import_archives_after_import(db_session: AsyncSession, monkeypatch):
    """After successful import, CSV should be archived to processed/."""
    csv_content = "Order Number,Payout,Fee,Currency,Disbursement ID,Date\nLZ-ARCH,10.00,1.00,THB,DISB-ARCH,2024-01-01\n"

    with tempfile.TemporaryDirectory() as tmpdir:
        csv_path = Path(tmpdir) / "lazada_payouts.csv"
        csv_path.write_text(csv_content, encoding="utf-8")

        monkeypatch.setenv("PAYOUT_CSV_DIR", tmpdir)
        result = await payout_csv_import_with_db(db_session)

        assert result["skipped"] is False
        assert not csv_path.exists()
        archive_path = Path(tmpdir) / "processed" / "lazada_payouts.csv"
        assert archive_path.exists()
