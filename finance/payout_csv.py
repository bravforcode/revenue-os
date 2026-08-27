"""CSV payout import — stubbed marketplace payout pull.

Each platform exports payouts as CSV. This module parses platform-specific
CSV formats and feeds normalized rows into `revenue_os.finance.payout_recon.reconcile_payouts`.

Supported formats:
  - Shopee: order_id, payout_amount, fee_amount, currency, settlement_ref, settlement_date
  - Lazada: order_id, order_number, payout, fee, currency, disbursement_id, date
  - TikTok: order_id, net_amount, service_fee, currency, transfer_id, payout_date

CSV import is an offline path (no live API); for live pull, see
channels.{shopee,lazada,tiktok_shop}.adapters.PayoutProvider.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime
from typing import Optional

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from ..enums import ChannelType
from .payout_recon import reconcile_payouts

logger = structlog.get_logger()


# ── platform CSV column maps ────────────────────────────────────────────────

_SHOPEE_COLUMNS = {
    "order_id": ["Order ID", "order_id", "order_sn"],
    "payout_amount": ["Payout Amount", "payout_amount", "net_amount"],
    "fee_amount": ["Fee Amount", "fee_amount", "service_fee"],
    "currency": ["Currency", "currency", "currency_code"],
    "settlement_ref": ["Settlement Ref", "settlement_ref", "disbursement_id", "transfer_id"],
    "settlement_date": ["Settlement Date", "settlement_date", "disbursement_date", "payout_date"],
}

_LAZADA_COLUMNS = {
    "order_id": ["Order Number", "order_number", "order_id", "order_item_id"],
    "payout_amount": ["Payout", "payout_amount", "net_amount"],
    "fee_amount": ["Fee", "fee_amount", "service_fee", "commission"],
    "currency": ["Currency", "currency", "currency_code"],
    "settlement_ref": ["Disbursement ID", "disbursement_id", "settlement_ref", "transfer_id"],
    "settlement_date": ["Date", "disbursement_date", "settlement_date", "payout_date"],
}

_TIKTOK_COLUMNS = {
    "order_id": ["Order ID", "order_id"],
    "payout_amount": ["Net Amount", "net_amount", "payout_amount"],
    "fee_amount": ["Service Fee", "service_fee", "fee_amount"],
    "currency": ["Currency", "currency", "currency_code"],
    "settlement_ref": ["Transfer ID", "transfer_id", "settlement_ref", "disbursement_id"],
    "settlement_date": ["Payout Date", "payout_date", "settlement_date"],
}

_PLATFORM_COLUMNS: dict[str, dict] = {
    ChannelType.SHOPEE.value: _SHOPEE_COLUMNS,
    ChannelType.LAZADA.value: _LAZADA_COLUMNS,
    ChannelType.TIKTOK_SHOP.value: _TIKTOK_COLUMNS,
}


# ── helpers ─────────────────────────────────────────────────────────────────

def _pick_column(headers: list[str], aliases: list[str]) -> Optional[str]:
    """Return first matching header from alias list, case-insensitive, or None."""
    norm = {h.strip().lower(): h for h in headers}
    for alias in aliases:
        if alias.lower() in norm:
            return norm[alias.lower()]
    return None


def _parse_cents(value: str) -> int:
    """Parse a currency string like '1,234.56' or '1234.56' into cents (int)."""
    cleaned = value.strip().replace(",", "")
    if not cleaned or cleaned == "-":
        return 0
    try:
        return int(round(float(cleaned) * 100))
    except (ValueError, TypeError):
        return 0


def _strip_bom(raw: str) -> str:
    """Strip UTF-8 BOM if present (common in Excel CSVs)."""
    if raw and raw[0] == "\ufeff":
        return raw[1:]
    return raw


# ── main parser ─────────────────────────────────────────────────────────────

def parse_payout_csv(raw_csv: str, platform: str) -> list[dict]:
    """Parse platform-specific payout CSV into normalized rows for reconcile_payouts.

    Returns list of dicts shaped: {order_id, payout_cents, fee_cents,
    currency, ref, raw_date_str}.  Caller passes to reconcile_payouts after
    currency/date normalization.
    """
    if platform not in _PLATFORM_COLUMNS:
        raise ValueError(f"Unsupported payout CSV platform: {platform!r}; "
                         f"must be one of {list(_PLATFORM_COLUMNS.keys())}")

    col_map = _PLATFORM_COLUMNS[platform]
    raw_csv = _strip_bom(raw_csv)
    reader = csv.DictReader(io.StringIO(raw_csv))
    if reader.fieldnames is None:
        return []

    headers = list(reader.fieldnames)
    mapped = {}
    for key, aliases in col_map.items():
        mapped[key] = _pick_column(headers, aliases)

    if not mapped["order_id"] or not mapped["payout_amount"]:
        raise ValueError(
            f"CSV missing required columns for {platform}: "
            f"need at least order_id and payout_amount. Found headers: {headers}"
        )

    rows: list[dict] = []
    for i, row in enumerate(reader, start=2):  # line 1 = header
        try:
            order_id = str(row.get(mapped["order_id"], "")).strip()
            if not order_id:
                logger.warning("csv_payout_skip_empty_order_id", line=i)
                continue

            payout_cents = _parse_cents(row.get(mapped["payout_amount"], "0"))
            fee_cents = _parse_cents(row.get(mapped["fee_amount"], "0")) if mapped.get("fee_amount") else 0
            currency = (row.get(mapped["currency"], "") or "THB").strip().upper() or "THB"
            ref = (row.get(mapped["settlement_ref"], "") or "").strip() or f"{platform}-csv-{order_id}-{i}"
            date_str = (row.get(mapped["settlement_date"], "") or "").strip()

            rows.append({
                "order_id": order_id,
                "payout_cents": payout_cents,
                "fee_cents": fee_cents,
                "currency": currency,
                "ref": ref,
                "raw_date_str": date_str,
            })
        except Exception as exc:
            logger.warning("csv_payout_row_error", line=i, err=str(exc))

    logger.info("csv_payout_parsed", platform=platform, rows=len(rows))
    return rows


# ── DB import entry point ───────────────────────────────────────────────────

async def import_payout_csv(db: AsyncSession, platform: str,
                            raw_csv: str) -> dict:
    """Parse CSV + reconcile payouts in one step.  Returns reconcile result."""
    rows = parse_payout_csv(raw_csv, platform)
    return await reconcile_payouts(db, platform, rows)


async def import_all_payout_csvs(db: AsyncSession,
                                 csvs: dict[str, str]) -> dict[str, dict]:
    """Import payout CSVs for multiple platforms at once.

    csvs: {platform_name: csv_content_str}
    Returns: {platform_name: reconcile_result}
    """
    results: dict[str, dict] = {}
    for platform, raw_csv in csvs.items():
        try:
            results[platform] = await import_payout_csv(db, platform, raw_csv)
        except Exception as exc:
            logger.exception("payout_csv_import_failed", platform=platform, err=str(exc))
            results[platform] = {"skipped": True, "reason": f"error: {exc}"}
    return results
