"""Stripe Connect payout export API endpoints.

GET /api/payouts/export/{platform}       — download CSV for one platform
GET /api/payouts/export/{platform}/summary — summary stats before export
"""
from __future__ import annotations

import io
from datetime import date
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from ..enums import ChannelType
from ..finance.stripe_export import (
    SUPPORTED_PLATFORMS,
    export_payout_csv,
    export_payout_csv_summary,
)

router = APIRouter()


class PayoutExportSummaryResponse(BaseModel):
    platform: str
    total_entries: int = 0
    by_type: dict[str, int] = Field(default_factory=dict)
    total_amount_cents: int = 0
    total_amount_display: str = "0.00"


@router.get("/payouts/export/{platform}")
async def export_payout_csv_endpoint(
    platform: str,
    start_date: Optional[date] = Query(None, description="Start date (inclusive), YYYY-MM-DD"),
    end_date: Optional[date] = Query(None, description="End date (exclusive), YYYY-MM-DD"),
    entry_type: Optional[str] = Query(None, description="Filter by entry type: payout, fee, charge, refund, adjustment"),
    request=None,
):
    """Download a CSV export of ledger entries for a platform.

    Filter by date range and entry type. The CSV contains:
    ledger_entry_id, order_id, platform_order_id, customer_email,
    entry_type, amount_cents, currency, description, settlement_ref, created_at.
    """
    if platform not in SUPPORTED_PLATFORMS:
        raise HTTPException(
            status_code=400,
            detail=f"Platform {platform!r} not supported. Must be one of: {sorted(SUPPORTED_PLATFORMS)}",
        )

    async with request.state.db_session as db:
        try:
            csv_content = await export_payout_csv(
                db, platform,
                start_date=start_date,
                end_date=end_date,
                entry_type=entry_type,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    # Build filename with date range
    filename_parts = [f"payout_{platform}"]
    if start_date:
        filename_parts.append(f"from_{start_date.isoformat()}")
    if end_date:
        filename_parts.append(f"to_{end_date.isoformat()}")
    filename = "_".join(filename_parts) + ".csv"

    buf = io.BytesIO(csv_content.encode("utf-8-sig"))  # BOM for Excel compat
    buf.seek(0)

    return StreamingResponse(
        buf,
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/payouts/export/{platform}/summary", response_model=PayoutExportSummaryResponse)
async def export_payout_summary_endpoint(
    platform: str,
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    request=None,
):
    """Get a summary of ledger entries for a platform (counts, totals by type).

    Useful for pre-export validation — shows how many rows and total amounts
    before downloading the full CSV.
    """
    if platform not in SUPPORTED_PLATFORMS:
        raise HTTPException(
            status_code=400,
            detail=f"Platform {platform!r} not supported. Must be one of: {sorted(SUPPORTED_PLATFORMS)}",
        )

    async with request.state.db_session as db:
        try:
            summary = await export_payout_csv_summary(
                db, platform,
                start_date=start_date,
                end_date=end_date,
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))

    return PayoutExportSummaryResponse(**summary)
