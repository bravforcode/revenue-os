"""
Webhook Event Log API — view, search, retry webhook events.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import WebhookEvent, AuditLog
from .deps import get_current_user, require_role

router = APIRouter(prefix="/api/webhooks/log", tags=["webhook-logs"])


def _serialize(w: WebhookEvent) -> dict:
    return {
        "id": str(w.id),
        "provider": w.provider,
        "event_id": w.event_id,
        "event_type": w.event_type,
        "platform": w.platform,
        "platform_event_id": w.platform_event_id,
        "status": w.status,
        "processed": w.processed,
        "processing_error": w.processing_error,
        "retry_count": w.retry_count,
        "received_at": w.received_at.isoformat() if w.received_at else None,
        "processed_at": w.processed_at.isoformat() if w.processed_at else None,
    }


@router.get("")
async def list_webhook_events(
    provider: Optional[str] = None,
    event_type: Optional[str] = None,
    status_filter: Optional[str] = Query(None, alias="status"),
    processed: Optional[bool] = None,
    has_error: Optional[bool] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(require_role("viewer")),
):
    """List webhook events with filters."""
    from ..db import get_db_session
    async with get_db_session() as session:
        q = select(WebhookEvent)
        if provider:
            q = q.where(WebhookEvent.provider == provider)
        if event_type:
            q = q.where(WebhookEvent.event_type == event_type)
        if status_filter:
            q = q.where(WebhookEvent.status == status_filter)
        if processed is not None:
            q = q.where(WebhookEvent.processed == processed)
        if has_error:
            q = q.where(WebhookEvent.processing_error.isnot(None))
        q = q.order_by(WebhookEvent.received_at.desc()).offset(offset).limit(limit)
        result = await session.execute(q)
        events = result.scalars().all()
        return {"events": [_serialize(e) for e in events], "count": len(events)}


@router.get("/stats")
async def webhook_stats(
    current_user: dict = Depends(require_role("viewer")),
):
    """Webhook event statistics by provider and status."""
    from ..db import get_db_session
    async with get_db_session() as session:
        # By provider
        by_provider = (await session.execute(
            select(WebhookEvent.provider, func.count())
            .group_by(WebhookEvent.provider)
        )).all()
        # By status
        by_status = (await session.execute(
            select(WebhookEvent.status, func.count())
            .group_by(WebhookEvent.status)
        )).all()
        # Error count
        error_count = (await session.execute(
            select(func.count()).where(WebhookEvent.processing_error.isnot(None))
        )).scalar() or 0
        return {
            "by_provider": {row[0]: row[1] for row in by_provider},
            "by_status": {row[0]: row[1] for row in by_status},
            "total_errors": error_count,
        }


@router.get("/{event_id}")
async def get_webhook_event(
    event_id: str,
    current_user: dict = Depends(require_role("viewer")),
):
    """Get webhook event by ID (with payload)."""
    from ..db import get_db_session
    async with get_db_session() as session:
        event = await session.get(WebhookEvent, event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Webhook event not found")
        data = _serialize(event)
        data["payload"] = event.payload  # include full payload for debugging
        return {"event": data}


@router.post("/{event_id}/retry")
async def retry_webhook_event(
    event_id: str,
    db: AsyncSession = Depends(require_role("manager")),
):
    """Retry processing a failed webhook event (manager+)."""
    from ..db import get_db_session
    async with get_db_session() as session:
        event = await session.get(WebhookEvent, event_id)
        if not event:
            raise HTTPException(status_code=404, detail="Webhook event not found")
        if event.processed:
            raise HTTPException(status_code=400, detail="Event already processed")
        event.status = "retrying"
        event.retry_count += 1
        session.add(AuditLog(
            event_type="webhook.retry",
            object_type="webhook_event",
            object_id=event_id,
            message=f"Webhook event {event.event_id} queued for retry (attempt {event.retry_count})",
        ))
        await session.flush()
        await session.commit()
        return {"status": "queued_for_retry", "retry_count": event.retry_count}
