"""
Supplier Order Management API — list, get, update status, tracking.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import SupplierOrder, AuditLog
from .deps import get_current_user, require_role

router = APIRouter(prefix="/api/suppliers", tags=["suppliers"])


class TrackingUpdate(BaseModel):
    tracking_number: str
    carrier: str = "other"


def _serialize(s: SupplierOrder) -> dict:
    return {
        "id": str(s.id),
        "order_id": str(s.order_id) if s.order_id else None,
        "supplier_name": s.supplier_name,
        "status": s.status,
        "tracking_number": s.tracking_number,
        "unit_cost_cents": s.unit_cost_cents,
        "quantity": s.quantity,
        "submitted_at": s.submitted_at.isoformat() if s.submitted_at else None,
        "shipped_at": s.shipped_at.isoformat() if s.shipped_at else None,
        "delivered_at": s.delivered_at.isoformat() if s.delivered_at else None,
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


@router.get("")
async def list_supplier_orders(
    status_filter: Optional[str] = Query(None, alias="status"),
    supplier: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(require_role("viewer")),
):
    from ..db import get_db_session
    async with get_db_session() as session:
        q = select(SupplierOrder)
        if status_filter:
            q = q.where(SupplierOrder.status == status_filter)
        if supplier:
            q = q.where(SupplierOrder.supplier_name == supplier)
        q = q.order_by(SupplierOrder.created_at.desc()).offset(offset).limit(limit)
        result = await session.execute(q)
        orders = result.scalars().all()
        return {"orders": [_serialize(o) for o in orders], "count": len(orders)}


@router.get("/{order_id}")
async def get_supplier_order(
    order_id: str,
    current_user: dict = Depends(require_role("viewer")),
):
    from ..db import get_db_session
    async with get_db_session() as session:
        order = await session.get(SupplierOrder, order_id)
        if not order:
            raise HTTPException(status_code=404, detail="Supplier order not found")
        return {"order": _serialize(order)}


@router.put("/{order_id}/tracking")
async def update_tracking(
    order_id: str,
    body: TrackingUpdate,
    db: AsyncSession = Depends(require_role("manager")),
):
    """Update tracking number on a supplier order."""
    from ..db import get_db_session
    async with get_db_session() as session:
        order = await session.get(SupplierOrder, order_id)
        if not order:
            raise HTTPException(status_code=404, detail="Supplier order not found")
        order.tracking_number = body.tracking_number
        order.raw = {**(order.raw or {}), "carrier": body.carrier}
        session.add(AuditLog(
            event_type="supplier.tracking.updated",
            object_type="supplier_order",
            object_id=order_id,
            message=f"Tracking updated: {body.tracking_number} ({body.carrier})",
            metadata_={"tracking_number": body.tracking_number, "carrier": body.carrier},
        ))
        await session.flush()
        await session.commit()
        return {"status": "updated", "order": _serialize(order)}


@router.put("/{order_id}/status")
async def update_supplier_status(
    order_id: str,
    new_status: str,
    db: AsyncSession = Depends(require_role("manager")),
):
    """Update supplier order status."""
    from ..db import get_db_session
    from datetime import datetime, timezone
    async with get_db_session() as session:
        order = await session.get(SupplierOrder, order_id)
        if not order:
            raise HTTPException(status_code=404, detail="Supplier order not found")
        old_status = order.status
        order.status = new_status
        if new_status == "shipped":
            order.shipped_at = datetime.now(timezone.utc)
        elif new_status == "delivered":
            order.delivered_at = datetime.now(timezone.utc)
        session.add(AuditLog(
            event_type="supplier.status_changed",
            object_type="supplier_order",
            object_id=order_id,
            message=f"Status: {old_status} → {new_status}",
            metadata_={"old_status": old_status, "new_status": new_status},
        ))
        await session.flush()
        await session.commit()
        return {"status": "updated", "order": _serialize(order)}
