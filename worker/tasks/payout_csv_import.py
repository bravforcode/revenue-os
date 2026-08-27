"""Marketplace payout CSV import (lock-wrapped) — scheduled CSV pull.

Wired to payout CSV files placed in a configured directory (env var
PAYOUT_CSV_DIR).  Each connected marketplace channel's CSV file is parsed
and reconciled via finance.payout_recon.  Idempotent per settlement ref.
"""
from __future__ import annotations

import os
from pathlib import Path

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from ...db import get_db_session
from ...core.db_ops import acquire_automation_lock
from ...finance.payout_csv import import_payout_csv
from ...enums import ChannelType

logger = structlog.get_logger()

LOCK_NAME = "payout_csv_import"

# Platforms that support CSV payout import
MARKETPLACE_PLATFORMS = [
    ChannelType.SHOPEE.value,
    ChannelType.LAZADA.value,
    ChannelType.TIKTOK_SHOP.value,
]

# CSV filenames expected per platform (configurable via env)
DEFAULT_CSV_NAMES = {
    ChannelType.SHOPEE.value: "shopee_payouts.csv",
    ChannelType.LAZADA.value: "lazada_payouts.csv",
    ChannelType.TIKTOK_SHOP.value: "tiktok_payouts.csv",
}


def _csv_dir() -> Path:
    """Get the CSV directory from env or default."""
    raw = os.getenv("PAYOUT_CSV_DIR", "")
    if raw:
        return Path(raw)
    return Path("payout_csvs")


async def payout_csv_import_with_db(db: AsyncSession) -> dict:
    """Import payout CSVs for all connected marketplace channels.

    Reads CSV files from PAYOUT_CSV_DIR (or ./payout_csvs/).
    File naming: {platform}_payouts.csv (configurable via DEFAULT_CSV_NAMES).
    Each platform's import is wrapped in the automation lock for safety.
    """
    async with acquire_automation_lock(db, LOCK_NAME, ttl_seconds=300) as acquired:
        if not acquired:
            return {"skipped": True, "reason": "lock_held_by_another_worker"}

        csv_dir = _csv_dir()
        if not csv_dir.is_dir():
            logger.info("payout_csv_dir_not_found", path=str(csv_dir))
            return {"skipped": True, "reason": f"csv_dir_not_found: {csv_dir}"}

        results: dict = {}
        for platform in MARKETPLACE_PLATFORMS:
            csv_name = DEFAULT_CSV_NAMES.get(platform, f"{platform}_payouts.csv")
            csv_path = csv_dir / csv_name

            if not csv_path.is_file():
                logger.debug("payout_csv_not_found", platform=platform, path=str(csv_path))
                results[platform] = {"skipped": True, "reason": "file_not_found"}
                continue

            try:
                raw_csv = csv_path.read_text(encoding="utf-8-sig")
                result = await import_payout_csv(db, platform, raw_csv)
                results[platform] = result

                # Archive processed CSV to prevent re-processing
                archive_dir = csv_dir / "processed"
                archive_dir.mkdir(exist_ok=True)
                csv_path.rename(archive_dir / csv_name)
                logger.info("payout_csv_imported", platform=platform, result=result)

            except Exception as exc:
                logger.exception("payout_csv_import_failed", platform=platform, err=str(exc))
                results[platform] = {"skipped": True, "reason": f"error: {exc}"}

        await db.commit()
        return {"skipped": False, "csv_dir": str(csv_dir), "platforms": results}


def payout_csv_import():
    """Sync wrapper for Celery task execution."""
    import asyncio

    async def _impl():
        async with get_db_session() as db:
            return await payout_csv_import_with_db(db)

    return asyncio.run(_impl())
