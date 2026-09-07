"""PromptPay payment status webhook endpoint.

POST /api/promptpay/callback — receive bank callback on QR payment
"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request

from ..core.rate_limiter import rate_limit_webhook
from ..services.promptpay_service import (
    handle_promptpay_callback,
    verify_promptpay_callback,
)

router = APIRouter()


@router.post("/promptpay/callback")
async def promptpay_callback(
    request: Request,
    x_promptpay_signature: str = Header(default=""),
):
    """Receive PromptPay payment confirmation callback from bank.

    All callbacks are HMAC-verified (HR-05) before processing.
    The handler auto-reconciles against pending orders and books ledger entries.
    """
    raw_body = await request.body()

    # Rate limit (HR-05: before HMAC check to prevent brute force)
    await rate_limit_webhook(request, "promptpay_callback")

    if not verify_promptpay_callback(raw_body, x_promptpay_signature):
        raise HTTPException(status_code=403, detail="Invalid PromptPay signature")

    import json
    try:
        body = json.loads(raw_body)
    except json.JSONDecodeError:
        raise HTTPException(status_code=400, detail="Invalid JSON") from None

    from ..db import (
        get_db_session,  # noqa: E402 (lazy: no middleware sets request.state.db_session)
    )
    async with get_db_session() as db:
        result = await handle_promptpay_callback(db, body)

    return result
