"""
Subscription Management API — list, get, create, cancel, billing portal.
"""
from __future__ import annotations

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Subscription, AuditLog
from ..services.billing_service import BillingService, PLAN_PRICES_CENTS
from .deps import get_current_user, require_role

router = APIRouter(prefix="/api/subscriptions", tags=["subscriptions"])


def _serialize(s: Subscription) -> dict:
    return {
        "id": str(s.id),
        "customer_email": s.customer_email,
        "plan": s.plan,
        "status": s.status,
        "price_cents": s.price_cents,
        "currency": s.currency,
        "stripe_subscription_id": s.stripe_subscription_id,
        "current_period_end": s.current_period_end.isoformat() if s.current_period_end else None,
        "canceled_at": s.canceled_at.isoformat() if s.canceled_at else None,
        "created_at": s.created_at.isoformat() if s.created_at else None,
    }


@router.get("")
async def list_subscriptions(
    status_filter: Optional[str] = Query(None, alias="status"),
    plan: Optional[str] = None,
    email: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(require_role("viewer")),
):
    from ..db import get_db_session
    async with get_db_session() as session:
        q = select(Subscription)
        if status_filter:
            q = q.where(Subscription.status == status_filter)
        if plan:
            q = q.where(Subscription.plan == plan)
        if email:
            q = q.where(Subscription.customer_email == email)
        q = q.order_by(Subscription.created_at.desc()).offset(offset).limit(limit)
        result = await session.execute(q)
        subs = result.scalars().all()
        return {"subscriptions": [_serialize(s) for s in subs], "count": len(subs)}


@router.get("/plans")
async def list_plans():
    """List available subscription plans and prices."""
    return {
        "plans": [
            {"name": name, "price_cents": price, "currency": "THB",
             "price_display": f"฿{price // 100:,.0f}/mo"}
            for name, price in PLAN_PRICES_CENTS.items()
        ]
    }


@router.get("/{sub_id}")
async def get_subscription(
    sub_id: str,
    current_user: dict = Depends(require_role("viewer")),
):
    from ..db import get_db_session
    async with get_db_session() as session:
        sub = await session.get(Subscription, sub_id)
        if not sub:
            raise HTTPException(status_code=404, detail="Subscription not found")
        return {"subscription": _serialize(sub)}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_subscription(
    email: EmailStr,
    plan: str,
    trial_days: int = Query(14, ge=0, le=90),
    db: AsyncSession = Depends(require_role("manager")),
):
    """Create a new subscription (manager+)."""
    if plan not in PLAN_PRICES_CENTS:
        raise HTTPException(status_code=400, detail=f"Invalid plan: {plan}")
    try:
        sub = await BillingService.create_subscription(db, str(email), plan, trial_days)
        return {"status": "created", "subscription": _serialize(sub)}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{sub_id}/cancel")
async def cancel_subscription(
    sub_id: str,
    db: AsyncSession = Depends(require_role("manager")),
):
    """Cancel a subscription (manager+)."""
    try:
        sub = await BillingService.cancel_subscription(db, UUID(sub_id))
        return {"status": "canceled", "subscription": _serialize(sub)}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{email}/portal")
async def get_billing_portal(
    email: str,
    current_user: dict = Depends(require_role("viewer")),
):
    """Get Stripe billing portal URL for a customer."""
    from ..db import get_db_session
    async with get_db_session() as session:
        try:
            url = await BillingService.create_portal_session(session, email)
            return {"portal_url": url}
        except ValueError as e:
            raise HTTPException(status_code=404, detail=str(e))
