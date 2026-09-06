"""
Customer Management API — CRUD, search, cross-platform identity.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.tenant import filter_by_tenant, set_tenant_on_instance
from ..models import AuditLog, Customer
from ..services.customer_identity import customer_profile
from .deps import require_role

router = APIRouter(prefix="/api/customers", tags=["customers"])


class CustomerCreate(BaseModel):
    email: EmailStr
    name: str | None = None
    stripe_customer_id: str | None = None
    tags: list | None = None
    notes: str | None = None


class WaitlistEntry(BaseModel):
    """Public waitlist signup payload. No auth required (the waitlist
    form on the marketing site is a public POST). Email is required;
    `source` is captured for attribution (e.g. 'launch_blog', 'twitter').
    """
    email: EmailStr
    name: str | None = None
    source: str | None = None
    channel: str | None = None  # the SEA channel they operate on (shopify, tiktok, ...)


class WaitlistEntryResponse(BaseModel):
    """Response shape for POST /api/customers/waitlist."""
    status: str  # 'created' | 'already_on_list'
    email: str
    position: int | None = None  # 1-indexed position on the list (None if duplicate)


class CustomerUpdate(BaseModel):
    name: str | None = None
    tags: list | None = None
    notes: str | None = None
    stripe_customer_id: str | None = None


def _serialize(c: Customer) -> dict:
    return {
        "id": str(c.id),
        "email": c.email,
        "name": c.name,
        "stripe_customer_id": c.stripe_customer_id,
        "total_spent_cents": c.total_spent_cents,
        "first_purchase_at": c.first_purchase_at.isoformat() if c.first_purchase_at else None,
        "last_purchase_at": c.last_purchase_at.isoformat() if c.last_purchase_at else None,
        "tags": c.tags,
        "notes": c.notes,
        "created_at": c.created_at.isoformat() if c.created_at else None,
    }


@router.get("")
async def list_customers(
    search: str | None = None,
    tag: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: dict = Depends(require_role("viewer")),
):
    from ..db import get_db_session
    async with get_db_session() as session:
        q = filter_by_tenant(select(Customer), Customer)
        if search:
            q = q.where(or_(
                Customer.email.ilike(f"%{search}%"),
                Customer.name.ilike(f"%{search}%"),
            ))
        q = q.order_by(Customer.created_at.desc()).offset(offset).limit(limit)
        result = await session.execute(q)
        customers = result.scalars().all()
        return {"customers": [_serialize(c) for c in customers], "count": len(customers)}


@router.get("/search")
async def search_customers(
    q: str = Query(..., min_length=1),
    current_user: dict = Depends(require_role("viewer")),
):
    """Search customers by email or name."""
    from ..db import get_db_session
    async with get_db_session() as session:
        query = filter_by_tenant(select(Customer), Customer).where(or_(
            Customer.email.ilike(f"%{q}%"),
            Customer.name.ilike(f"%{q}%"),
        )).limit(20)
        result = await session.execute(query)
        customers = result.scalars().all()
        return {"customers": [_serialize(c) for c in customers]}


@router.get("/profile/{email:path}")
async def get_customer_profile(
    email: str,
    current_user: dict = Depends(require_role("viewer")),
):
    """Get cross-platform customer profile (orders across all platforms)."""
    from ..db import get_db_session
    async with get_db_session() as session:
        profile = await customer_profile(session, email)
        if not profile:
            raise HTTPException(status_code=404, detail="Customer not found")
        return {"profile": profile}


@router.get("/{customer_id}")
async def get_customer(
    customer_id: str,
    current_user: dict = Depends(require_role("viewer")),
):
    from ..db import get_db_session
    async with get_db_session() as session:
        customer = await session.get(Customer, customer_id)
        if not customer:
            raise HTTPException(status_code=404, detail="Customer not found")
        return {"customer": _serialize(customer)}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_customer(
    body: CustomerCreate,
    db: AsyncSession = Depends(require_role("manager")),
):
    from ..db import get_db_session
    async with get_db_session() as session:
        existing = await session.scalar(
            select(Customer).where(Customer.email == body.email))
        if existing:
            raise HTTPException(status_code=409, detail="Customer already exists")
        customer = Customer(
            email=body.email, name=body.name,
            stripe_customer_id=body.stripe_customer_id,
            tags=body.tags or [], notes=body.notes,
        )
        set_tenant_on_instance(customer)
        session.add(customer)
        session.add(AuditLog(
            event_type="customer.created",
            object_type="customer",
            message=f"Customer {body.email} created",
        ))
        await session.flush()
        await session.commit()
        return {"status": "created", "customer": _serialize(customer)}


@router.post("/waitlist", response_model=WaitlistEntryResponse)
async def join_waitlist(
    body: WaitlistEntry,
) -> WaitlistEntryResponse:
    """Public waitlist signup. No auth required.

    Idempotent on email: re-POSTing the same email returns
    `status='already_on_list'` (HTTP 200) without creating a duplicate
    Customer row. Position is the 1-indexed order of the email in
    the full waitlist (oldest signup is position 1).

    The Customer row is created with:
      - tags: ['waitlist', source, channel]  (or just 'waitlist' if both unset)
      - notes: 'waitlist signup from {source}'

    This endpoint is the SEA proof-to-profit funnel entry-point per
    .agents/product-marketing-context.md: each signup becomes a sales
    lead for the 3-tier diagnostic/pilot/retainer surface.
    """
    from ..db import get_db_session
    async with get_db_session() as session:
        existing = await session.scalar(
            select(Customer).where(Customer.email == body.email),
        )
        if existing:
            return WaitlistEntryResponse(
                status="already_on_list",
                email=body.email,
                position=None,
            )
        # Build the tag set deterministically so we can dedupe by tag-search.
        tags: list[str] = ["waitlist"]
        if body.source:
            tags.append(f"src:{body.source}")
        if body.channel:
            tags.append(f"ch:{body.channel}")
        notes_parts = ["waitlist signup"]
        if body.source:
            notes_parts.append(f"from {body.source}")
        if body.channel:
            notes_parts.append(f"channel={body.channel}")
        notes = "; ".join(notes_parts)
        customer = Customer(
            email=body.email,
            name=body.name,
            tags=tags,
            notes=notes,
        )
        set_tenant_on_instance(customer)
        session.add(customer)
        session.add(AuditLog(
            event_type="waitlist.joined",
            object_type="customer",
            message=(
                f"Waitlist signup: {body.email}"
                + (f" from {body.source}" if body.source else "")
                + (f" channel={body.channel}" if body.channel else "")
            ),
        ))
        await session.flush()
        # Compute position as the count of all waitlist entries (new
        # signup is the last). Uses NOW() in the DB so we don't depend
        # on the in-Python customer.created_at (which is None before
        # the server_default fires).
        from sqlalchemy import func, text
        older = await session.scalar(
            select(func.count(Customer.id))
            .where(
                Customer.tags.contains(["waitlist"]),
                Customer.created_at <= text("now()"),
            ),
        )
        await session.commit()
        return WaitlistEntryResponse(
            status="created",
            email=body.email,
            position=int(older or 0),
        )


@router.put("/{customer_id}")
async def update_customer(
    customer_id: str,
    body: CustomerUpdate,
    db: AsyncSession = Depends(require_role("manager")),
):
    from ..db import get_db_session
    async with get_db_session() as session:
        customer = await session.get(Customer, customer_id)
        if not customer:
            raise HTTPException(status_code=404, detail="Customer not found")
        updates = body.model_dump(exclude_unset=True)
        for k, v in updates.items():
            if hasattr(customer, k):
                setattr(customer, k, v)
        session.add(AuditLog(
            event_type="customer.updated",
            object_type="customer",
            object_id=customer_id,
            message=f"Customer updated: {list(updates.keys())}",
        ))
        await session.flush()
        await session.commit()
        return {"status": "updated", "customer": _serialize(customer)}
