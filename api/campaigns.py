"""
Campaign Management API — CRUD for RevenueCampaign with status transitions.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from ..enums import CampaignStatus
from ..models import RevenueCampaign, AuditLog
from .deps import get_current_user, require_role

router = APIRouter(prefix="/api/campaigns", tags=["campaigns"])


# ── Schemas ─────────────────────────────────────────────────────────────────

class CampaignCreate(BaseModel):
    name: str
    slug: Optional[str] = None
    product_id: Optional[str] = None
    objective: str = "lead_to_sale"
    target_audience: Optional[str] = None
    offer_angle: Optional[str] = None
    primary_cta: Optional[str] = None
    budget_cents: int = 0
    target_revenue_cents: int = 0
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class CampaignUpdate(BaseModel):
    name: Optional[str] = None
    objective: Optional[str] = None
    target_audience: Optional[str] = None
    offer_angle: Optional[str] = None
    primary_cta: Optional[str] = None
    budget_cents: Optional[int] = None
    target_revenue_cents: Optional[int] = None
    utm_source: Optional[str] = None
    utm_medium: Optional[str] = None
    utm_campaign: Optional[str] = None
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class CampaignStatusUpdate(BaseModel):
    status: str
    paused_reason: Optional[str] = None


def _serialize(c: RevenueCampaign) -> dict:
    return {
        "id": str(c.id),
        "name": c.name,
        "slug": c.slug,
        "status": c.status.value if hasattr(c.status, "value") else c.status,
        "objective": c.objective,
        "target_audience": c.target_audience,
        "offer_angle": c.offer_angle,
        "primary_cta": c.primary_cta,
        "budget_cents": c.budget_cents,
        "spend_cents": c.spend_cents,
        "target_revenue_cents": c.target_revenue_cents,
        "actual_revenue_cents": c.actual_revenue_cents,
        "utm_source": c.utm_source,
        "utm_medium": c.utm_medium,
        "utm_campaign": c.utm_campaign,
        "product_id": str(c.product_id) if c.product_id else None,
        "paused_reason": c.paused_reason,
        "start_date": str(c.start_date) if c.start_date else None,
        "end_date": str(c.end_date) if c.end_date else None,
        "created_at": c.created_at.isoformat() if c.created_at else None,
        "updated_at": c.updated_at.isoformat() if c.updated_at else None,
    }


# ── Endpoints ───────────────────────────────────────────────────────────────

@router.get("")
async def list_campaigns(
    status_filter: Optional[str] = Query(None, alias="status"),
    product_id: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(require_role("viewer")),
    current_user: dict = Depends(get_current_user),
):
    """List campaigns with optional filters."""
    from ..db import get_db_session
    async with get_db_session() as session:
        q = select(RevenueCampaign)
        if status_filter:
            q = q.where(RevenueCampaign.status == status_filter)
        if product_id:
            q = q.where(RevenueCampaign.product_id == product_id)
        q = q.order_by(RevenueCampaign.created_at.desc()).offset(offset).limit(limit)
        result = await session.execute(q)
        campaigns = result.scalars().all()
        return {"campaigns": [_serialize(c) for c in campaigns], "count": len(campaigns)}


@router.get("/{campaign_id}")
async def get_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(require_role("viewer")),
):
    """Get campaign by ID."""
    from ..db import get_db_session
    async with get_db_session() as session:
        campaign = await session.get(RevenueCampaign, campaign_id)
        if not campaign:
            raise HTTPException(status_code=404, detail="Campaign not found")
        return {"campaign": _serialize(campaign)}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_campaign(
    body: CampaignCreate,
    db: AsyncSession = Depends(require_role("manager")),
):
    """Create a new campaign (manager+)."""
    from ..db import get_db_session
    import re
    async with get_db_session() as session:
        slug = body.slug or re.sub(r'[^a-z0-9]+', '-', body.name.lower()).strip('-')
        campaign = RevenueCampaign(
            name=body.name,
            slug=slug,
            status=CampaignStatus.DRAFT,
            objective=body.objective,
            target_audience=body.target_audience,
            offer_angle=body.offer_angle,
            primary_cta=body.primary_cta,
            budget_cents=body.budget_cents,
            target_revenue_cents=body.target_revenue_cents,
            product_id=body.product_id,
            utm_source=body.utm_source,
            utm_medium=body.utm_medium,
            utm_campaign=body.utm_campaign,
        )
        session.add(campaign)
        session.add(AuditLog(
            event_type="campaign.created",
            object_type="campaign",
            message=f"Campaign '{body.name}' created",
            metadata_={"name": body.name, "budget_cents": body.budget_cents},
        ))
        await session.flush()
        await session.commit()
        return {"status": "created", "campaign": _serialize(campaign)}


@router.put("/{campaign_id}")
async def update_campaign(
    campaign_id: str,
    body: CampaignUpdate,
    db: AsyncSession = Depends(require_role("manager")),
):
    """Update campaign fields (manager+)."""
    from ..db import get_db_session
    async with get_db_session() as session:
        campaign = await session.get(RevenueCampaign, campaign_id)
        if not campaign:
            raise HTTPException(status_code=404, detail="Campaign not found")
        updates = body.model_dump(exclude_unset=True)
        for k, v in updates.items():
            if hasattr(campaign, k):
                setattr(campaign, k, v)
        session.add(AuditLog(
            event_type="campaign.updated",
            object_type="campaign",
            object_id=campaign_id,
            message=f"Campaign updated: {list(updates.keys())}",
            metadata_={"updated_fields": list(updates.keys())},
        ))
        await session.flush()
        await session.commit()
        return {"status": "updated", "campaign": _serialize(campaign)}


@router.put("/{campaign_id}/status")
async def update_campaign_status(
    campaign_id: str,
    body: CampaignStatusUpdate,
    db: AsyncSession = Depends(require_role("manager")),
):
    """Transition campaign status (manager+)."""
    from ..db import get_db_session
    async with get_db_session() as session:
        campaign = await session.get(RevenueCampaign, campaign_id)
        if not campaign:
            raise HTTPException(status_code=404, detail="Campaign not found")
        try:
            new_status = CampaignStatus(body.status)
        except ValueError:
            raise HTTPException(status_code=400, detail=f"Invalid status: {body.status}")
        old_status = campaign.status
        campaign.status = new_status
        if body.paused_reason:
            campaign.paused_reason = body.paused_reason
        session.add(AuditLog(
            event_type="campaign.status_changed",
            object_type="campaign",
            object_id=campaign_id,
            message=f"Campaign status: {old_status} → {new_status}",
            metadata_={"old_status": str(old_status), "new_status": str(new_status)},
        ))
        await session.flush()
        await session.commit()
        return {"status": "updated", "campaign": _serialize(campaign)}


@router.delete("/{campaign_id}")
async def delete_campaign(
    campaign_id: str,
    db: AsyncSession = Depends(require_role("admin")),
):
    """Delete campaign (admin only)."""
    from ..db import get_db_session
    async with get_db_session() as session:
        campaign = await session.get(RevenueCampaign, campaign_id)
        if not campaign:
            raise HTTPException(status_code=404, detail="Campaign not found")
        campaign.status = CampaignStatus.ARCHIVED
        session.add(AuditLog(
            event_type="campaign.archived",
            object_type="campaign",
            object_id=campaign_id,
            message=f"Campaign '{campaign.name}' archived",
        ))
        await session.flush()
        await session.commit()
        return {"status": "archived"}
