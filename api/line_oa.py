"""LINE Official Account webhook + approval API endpoints.

POST /api/line/webhook    — receive LINE events (HMAC-verified, HR-05)
GET  /api/approvals/{id}/line — quick-approve/reject via LINE button click
"""
from __future__ import annotations

from datetime import UTC

from fastapi import APIRouter, Header, HTTPException, Request

from ..enums import ApprovalStatus
from ..models import Approval
from ..services.line_oa_service import (
    handle_line_webhook,
    verify_line_webhook,
)

router = APIRouter()


# ── LINE webhook (HR-05: HMAC verified before processing) ──────────────────

@router.post("/line/webhook")
async def line_webhook(
    request: Request,
    x_line_signature: str = Header(default=""),
):
    """Receive LINE webhook events.

    All events are HMAC-verified (HR-05) before processing.
    """
    raw_body = await request.body()

    if not verify_line_webhook(raw_body, x_line_signature):
        raise HTTPException(status_code=403, detail="Invalid LINE signature")

    import json
    try:
        body = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON") from None

    from ..db import (
        get_db_session,  # noqa: E402 (lazy: no middleware sets request.state.db_session)
    )
    async with get_db_session() as db:
        result = await handle_line_webhook(db, body)

    return result


# ── Quick approval via LINE button click ────────────────────────────────────

@router.get("/approvals/{approval_id}/line")
async def line_approval_decision(
    approval_id: str,
    decision: str,
    request: Request,
):
    """Handle LINE approval button click (approve/reject).

    Called when user clicks the approve/reject button in a LINE Flex Message.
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

        from datetime import datetime
        approval.status = ApprovalStatus.APPROVED if decision == "approved" else ApprovalStatus.REJECTED
        approval.reviewed_at = datetime.now(UTC)
        await db.commit()

    return {
        "status": "ok",
        "decision": decision,
        "approval_id": approval_id,
        "message": f"Approval {decision}",
    }
