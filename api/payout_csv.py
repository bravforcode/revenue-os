"""Payout CSV import API endpoints.

POST /api/payouts/csv/{platform}  — import payout CSV for one platform
POST /api/payouts/csv              — import payout CSVs for multiple platforms
"""
from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field

from ..enums import ChannelType
from ..finance.payout_csv import import_payout_csv, parse_payout_csv

router = APIRouter()

SUPPORTED_PAYOUT_PLATFORMS = {
    ChannelType.SHOPEE.value,
    ChannelType.LAZADA.value,
    ChannelType.TIKTOK_SHOP.value,
}


class PayoutCsvResponse(BaseModel):
    platform: str
    matched: int = 0
    created: int = 0
    skipped: int = 0
    error: str | None = None


class PayoutCsvBatchRequest(BaseModel):
    platform: str = Field(..., min_length=1, max_length=50)
    csv_content: str = Field(..., min_length=1)


class PayoutCsvBatchResponse(BaseModel):
    results: dict[str, dict]


@router.post("/payouts/csv/{platform}", response_model=PayoutCsvResponse)
async def import_payout_csv_endpoint(
    platform: str,
    file: UploadFile = File(...),
    request=None,
):
    """Import a payout CSV file for a specific marketplace platform.

    Platform must be one of: shopee, lazada, tiktok_shop.
    File must be a valid CSV with the expected columns for the platform.
    """
    if platform not in SUPPORTED_PAYOUT_PLATFORMS:
        raise HTTPException(
            status_code=400,
            detail=f"Platform {platform!r} not supported for CSV import. "
                   f"Must be one of: {sorted(SUPPORTED_PAYOUT_PLATFORMS)}",
        )

    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="File must be a .csv file")

    raw = await file.read()
    try:
        csv_content = raw.decode("utf-8-sig")  # handles BOM
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 encoded CSV") from None

    # Validate first (parse only)
    try:
        rows = parse_payout_csv(csv_content, platform)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if not rows:
        return PayoutCsvResponse(platform=platform, matched=0, created=0, skipped=0)

    # Import into DB
    from ..db import (
        get_db_session,  # noqa: E402 (lazy: no middleware sets request.state.db_session)
    )
    async with get_db_session() as db:
        result = await import_payout_csv(db, platform, csv_content)

    return PayoutCsvResponse(
        platform=platform,
        matched=result.get("matched", 0),
        created=result.get("created", 0),
        skipped=result.get("skipped", 0),
    )


@router.post("/payouts/csv", response_model=PayoutCsvBatchResponse)
async def import_payout_csv_batch_endpoint(
    file: UploadFile = File(...),
    request=None,
):
    """Import a combined payout CSV with a 'platform' column.

    CSV must include a 'platform' column (shopee|lazada|tiktok_shop).
    Rows are grouped by platform and reconciled separately.
    """
    raw = await file.read()
    try:
        csv_content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 encoded CSV") from None

    # Parse as generic CSV to check for platform column
    import csv
    import io
    csv_content_clean = csv_content.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(csv_content_clean))
    if reader.fieldnames is None or "platform" not in reader.fieldnames:
        raise HTTPException(
            status_code=422,
            detail="Batch CSV must have a 'platform' column (shopee|lazada|tiktok_shop)",
        )

    # Group rows by platform
    by_platform: dict[str, list[str]] = {}
    for row in reader:
        plat = (row.get("platform") or "").strip().lower()
        if plat not in SUPPORTED_PAYOUT_PLATFORMS:
            continue
        if plat not in by_platform:
            by_platform[plat] = []
        # Reconstruct a CSV for this platform
        if not by_platform[plat]:
            by_platform[plat] = ",".join(k for k in reader.fieldnames if k != "platform") + "\n"
        filtered = {k: v for k, v in row.items() if k != "platform"}
        by_platform[plat].append(",".join(filtered.values()))

    if not by_platform:
        return PayoutCsvBatchResponse(results={})

    # Convert grouped rows back to CSV strings per platform
    csvs: dict[str, str] = {}
    for plat, lines in by_platform.items():
        csvs[plat] = "".join(lines)

    from ..db import (
        get_db_session,  # noqa: E402 (lazy: no middleware sets request.state.db_session)
    )
    from ..finance.payout_csv import import_all_payout_csvs
    async with get_db_session() as db:
        results = await import_all_payout_csvs(db, csvs)

    return PayoutCsvBatchResponse(results=results)


@router.post("/payouts/csv/preview")
async def preview_payout_csv(
    platform: str = Form(...),
    file: UploadFile = File(...),
):
    """Preview parsed payout CSV rows without importing.

    Useful for validating CSV format before committing.
    """
    if platform not in SUPPORTED_PAYOUT_PLATFORMS:
        raise HTTPException(
            status_code=400,
            detail=f"Platform {platform!r} not supported",
        )

    raw = await file.read()
    try:
        csv_content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 encoded CSV") from None

    try:
        rows = parse_payout_csv(csv_content, platform)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {
        "platform": platform,
        "row_count": len(rows),
        "first_5": rows[:5],
        "total_payout_cents": sum(r["payout_cents"] for r in rows),
        "total_fee_cents": sum(r["fee_cents"] for r in rows),
    }
