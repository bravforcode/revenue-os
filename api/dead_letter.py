"""Dead-letter queue API for PromptPay unmatched callbacks.

GET  /api/promptpay/dead-letters           — list dead-lettered callbacks
POST /api/promptpay/dead-letters/retry     — trigger retry of all pending dead letters
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..services.promptpay_dead_letter import (
    MAX_RETRIES,
    get_dead_letters,
    retry_dead_letters,
)

router = APIRouter()


class DeadLetterResponse(BaseModel):
    callback_id: str
    payload: dict | None = None
    retry_count: int = 0
    error: str | None = None
    created_at: str | None = None


class DeadLetterListResponse(BaseModel):
    count: int = 0
    max_retries: int = MAX_RETRIES
    items: list[DeadLetterResponse] = Field(default_factory=list)


class DeadLetterRetryResponse(BaseModel):
    retried: int = 0
    matched: int = 0
    failed: int = 0
    pending_manual_review: int = 0


@router.get("/promptpay/dead-letters", response_model=DeadLetterListResponse)
async def list_dead_letters(
    request: Request,
    include_exhausted: bool = False,
):
    """List dead-lettered PromptPay callbacks.

    By default only shows retries that haven't been exhausted.
    Set include_exhausted=true to see all, including those needing manual review.
    """
    from ..db import (
        get_db_session,  # noqa: E402 (lazy: no middleware sets request.state.db_session)
    )
    async with get_db_session() as db:
        items = await get_dead_letters(db, include_exhausted=include_exhausted)

    return DeadLetterListResponse(
        count=len(items),
        items=[DeadLetterResponse(**item) for item in items],
    )


@router.post("/promptpay/dead-letters/retry", response_model=DeadLetterRetryResponse)
async def retry_dead_letters_endpoint(request: Request):
    """Trigger retry of all pending dead-lettered PromptPay callbacks.

    Retries callbacks that haven't exceeded MAX_RETRIES. Callbacks that
    match an order will be reconciled. Exhausted callbacks are left for
    manual review.
    """
    from ..db import (
        get_db_session,  # noqa: E402 (lazy: no middleware sets request.state.db_session)
    )
    async with get_db_session() as db:
        result = await retry_dead_letters(db)

    if result.get("skipped"):
        raise HTTPException(status_code=409, detail="Retry already in progress")

    return DeadLetterRetryResponse(**result)
