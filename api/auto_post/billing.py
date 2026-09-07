"""Authenticated checkout and signed subscription lifecycle boundary."""
import os

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from ...services.auto_post.billing import BillingError, BillingService, has_entitlement
from ...services.auto_post.stripe_gateway import StripeGateway, validate_redirect, verify_event
from .deps import db_session, require_access

router = APIRouter(prefix="/api/auto-post/billing", tags=["outreach-billing"])


class CheckoutInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    success_url: str = Field(max_length=2048)
    cancel_url: str = Field(max_length=2048)


@router.get("/status")
async def status(access=Depends(require_access("viewer")), db=Depends(db_session)):
    return {"product": "active_outreach", "monthly_thb": 2000,
            "entitled": await has_entitlement(db, access["tenant_id"])}


@router.post("/checkout")
async def checkout(body: CheckoutInput, access=Depends(require_access("admin")), db=Depends(db_session)):
    try:
        validate_redirect(body.success_url)
        validate_redirect(body.cancel_url)
        service = BillingService(db, StripeGateway(), price_id=os.getenv("OUTREACH_STRIPE_PRICE_ID", ""))
        return await service.checkout(tenant_id=access["tenant_id"], email=access["user"]["email"],
                                      **body.model_dump())
    except BillingError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        # Stripe exception text can contain request details. Never expose it.
        raise HTTPException(503, "Billing provider unavailable; retry uses the same checkout intent") from None


async def process_verified_event(event, db):
    try:
        return await BillingService(db, StripeGateway(),
            price_id=os.getenv("OUTREACH_STRIPE_PRICE_ID", "")).process_event(event)
    except BillingError as exc:
        raise HTTPException(409, str(exc)) from None
    except Exception:
        raise HTTPException(503, "Subscription synchronization unavailable") from None


@router.post("/webhook")
async def webhook(request: Request, signature: str | None = Header(None, alias="Stripe-Signature"),
                  db=Depends(db_session)):
    try:
        event = verify_event(await request.body(), signature or "", os.getenv("STRIPE_WEBHOOK_SECRET", ""))
    except ValueError:
        raise HTTPException(400, "Stripe signature verification failed") from None
    return {"status": await process_verified_event(event, db)}
