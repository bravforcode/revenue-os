"""
Approval list + decision API.

The dashboard Approvals page needs three operations the backend did not
expose (only LINE/Telegram button webhooks existed):
  GET  /api/approvals            — list (status filter, viewer+)
  POST /api/approvals/{id}/approve — approve a pending item (manager+)
  POST /api/approvals/{id}/reject  — reject a pending item (manager+)

All three delegate to services/approval_service.py:ApprovalService
(the same code path the LINE/Telegram handlers use), so decisions made
here carry the same audit trail (approval.approved / approval.rejected
AuditLog rows) and the same WebSocket notification.
"""
from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import func, select

from ..db import get_db_session
from ..enums import ApprovalStatus
from ..models import Approval
from ..services.approval_service import (
    ApprovalService,
    _auto_approve_allowlist,
)
from .deps import require_role

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


class ApproveRequest(BaseModel):
    notes: str | None = None


class RejectRequest(BaseModel):
    reason: str | None = None
    notes: str | None = None


def _serialize(a: Approval) -> dict:
    return {
        "id": str(a.id),
        "object_type": a.object_type,
        "object_id": str(a.object_id),
        "title": a.title,
        "preview": a.preview,
        "status": a.status.value if hasattr(a.status, "value") else str(a.status),
        "requested_by": a.requested_by_agent,
        "requested_by_agent": a.requested_by_agent,
        "notes": a.reason,
        "reason": a.reason,
        "ceo_notes": a.ceo_notes,
        "requested_at": a.requested_at.isoformat() if a.requested_at else None,
        "created_at": a.requested_at.isoformat() if a.requested_at else None,
        "decided_at": a.reviewed_at.isoformat() if a.reviewed_at else None,
        "reviewed_at": a.reviewed_at.isoformat() if a.reviewed_at else None,
        "expires_at": a.expires_at.isoformat() if a.expires_at else None,
    }


@router.get("")
async def list_approvals(
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(require_role("viewer")),
):
    """List approvals, newest pending first. `status` filters by
    pending/approved/rejected/expired; omit for all."""

    async with get_db_session() as session:
        q = select(Approval)
        if status_filter:
            try:
                st = ApprovalStatus(status_filter)
            except ValueError:
                raise HTTPException(
                    status_code=400, detail=f"Invalid status: {status_filter}"
                ) from None
            q = q.where(Approval.status == st)
        # Pending first (oldest pending at top — most urgent), then rest
        # by request time descending.
        total = await session.scalar(
            select(func.count(Approval.id)).select_from(q.subquery())
        ) or 0
        result = await session.execute(
            q.order_by(Approval.requested_at.desc()).limit(limit)
        )
        items = result.scalars().all()
        return {"approvals": [_serialize(a) for a in items], "total": len(items), "count": total}


@router.get("/policy")
async def auto_approve_policy(
    current_user: dict = Depends(require_role("viewer")),
):
    """Show the live auto-approval policy (which object types / agents
    skip the human queue). Values come from env; empty lists mean the
    policy is disabled and everything waits for a human."""
    obj_types = sorted(_auto_approve_allowlist("AUTO_APPROVE_OBJECT_TYPES"))
    agents = sorted(_auto_approve_allowlist("AUTO_APPROVE_AGENTS"))
    return {
        "enabled": bool(obj_types or agents),
        "object_types": obj_types,
        "agents": agents,
    }


@router.post("/{approval_id}/approve")
async def approve_approval(
    approval_id: UUID,
    body: ApproveRequest,
    current_user: dict = Depends(require_role("manager")),
):
    """Approve a pending item. Only the acting manager's decision is
    recorded (ceo_notes); the audit trail mirrors the LINE/Telegram path."""

    async with get_db_session() as session:
        try:
            approval = await ApprovalService.approve(
                session, approval_id, ceo_notes=body.notes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        await session.commit()
        return {"status": "approved", "approval": _serialize(approval)}


@router.post("/{approval_id}/reject")
async def reject_approval(
    approval_id: UUID,
    body: RejectRequest,
    current_user: dict = Depends(require_role("manager")),
):
    """Reject a pending item with a reason (required — empty reasons
    hide why money did not move)."""
    if not (body.reason or "").strip():
        raise HTTPException(status_code=400, detail="Rejection reason is required")

    async with get_db_session() as session:
        try:
            approval = await ApprovalService.reject(
                session, approval_id,
                reason=body.reason.strip(),
                ceo_notes=body.notes,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        await session.commit()
        return {"status": "rejected", "approval": _serialize(approval)}
