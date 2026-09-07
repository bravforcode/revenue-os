"""Telegram bot webhook + approval API endpoints.

POST /api/telegram/webhook  — receive Telegram updates (HMAC-verified, HR-05)
GET  /api/approvals/{id}/telegram — quick-approve/reject via Telegram button click
"""
from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Header, HTTPException, Request

from ..core.rate_limiter import rate_limit_webhook
from ..enums import ApprovalStatus
from ..models import Approval
from ..services.telegram_service import (
    handle_telegram_update,
    verify_telegram_update,
)

router = APIRouter()


# ── Telegram webhook (HR-05: verified before processing) ───────────────────

@router.post("/telegram/webhook")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str = Header(default=""),
):
    """Receive Telegram webhook updates.

    All updates are HMAC-verified (HR-05) via secret_token before processing.
    """
    raw_body = await request.body()

    # Rate limit
    await rate_limit_webhook(request, "telegram_webhook")

    if not verify_telegram_update(raw_body, x_telegram_bot_api_secret_token):
        raise HTTPException(status_code=403, detail="Invalid Telegram secret token")

    import json
    try:
        body = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON") from None

    from ..db import (
        get_db_session,  # noqa: E402 (lazy: no middleware sets request.state.db_session)
    )
    async with get_db_session() as db:
        result = await handle_telegram_update(db, body)

    return result


# ── Quick approval via Telegram button click ───────────────────────────────

@router.get("/approvals/{approval_id}/telegram")
async def telegram_approval_decision(
    approval_id: str,
    decision: str,
    request: Request,
):
    """Handle Telegram approval button click (approve/reject).

    Decision must be "approved" or "rejected".
    """
    if decision not in ("approved", "rejected"):
        raise HTTPException(status_code=400, detail="decision must be approved or rejected")

    from ..db import (
        get_db_session,  # noqa: E402 (lazy: no middleware sets request.state.db_session)
    )
    async with get_db_session() as db:
        approval = await db.get(Approval, approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail="Approval not found")

        if approval.status != ApprovalStatus.PENDING:
            return {
                "status": "already_decided",
                "current_status": approval.status.value,
                "approval_id": approval_id,
            }

        approval.status = ApprovalStatus.APPROVED if decision == "approved" else ApprovalStatus.REJECTED
        approval.reviewed_at = datetime.now(UTC)
        await db.commit()

    return {
        "status": "ok",
        "decision": decision,
        "approval_id": approval_id,
        "message": f"Approval {decision}",
    }
