"""
Audit Log Viewer API — query system audit trail.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AuditLog
from .deps import get_current_user, require_role

router = APIRouter(prefix="/api/audit", tags=["audit"])


def _serialize(a: AuditLog) -> dict:
    return {
        "id": str(a.id),
        "event_type": a.event_type,
        "object_type": a.object_type,
        "object_id": str(a.object_id) if a.object_id else None,
        "message": a.message,
        "metadata": a.metadata_,
        "created_at": a.created_at.isoformat() if a.created_at else None,
    }


@router.get("")
async def list_audit_logs(
    event_type: Optional[str] = None,
    object_type: Optional[str] = None,
    search: Optional[str] = None,
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(require_role("viewer")),
):
    """List audit log entries with filters."""
    from ..db import get_db_session
    async with get_db_session() as session:
        q = select(AuditLog)
        if event_type:
            q = q.where(AuditLog.event_type == event_type)
        if object_type:
            q = q.where(AuditLog.object_type == object_type)
        if search:
            q = q.where(AuditLog.message.ilike(f"%{search}%"))
        q = q.order_by(AuditLog.created_at.desc()).offset(offset).limit(limit)
        result = await session.execute(q)
        logs = result.scalars().all()
        return {"logs": [_serialize(a) for a in logs], "count": len(logs)}


@router.get("/event-types")
async def list_event_types(
    current_user: dict = Depends(require_role("viewer")),
):
    """List distinct event types in audit log."""
    from ..db import get_db_session
    async with get_db_session() as session:
        result = await session.execute(
            select(AuditLog.event_type, func.count()).group_by(AuditLog.event_type)
            .order_by(func.count().desc())
        )
        types = [{"event_type": row[0], "count": row[1]} for row in result.all()]
        return {"event_types": types}


@router.get("/{log_id}")
async def get_audit_log(
    log_id: str,
    current_user: dict = Depends(require_role("viewer")),
):
    """Get audit log entry by ID."""
    from ..db import get_db_session
    async with get_db_session() as session:
        log = await session.get(AuditLog, log_id)
        if not log:
            from fastapi import HTTPException
            raise HTTPException(status_code=404, detail="Audit log not found")
        return {"log": _serialize(log)}
