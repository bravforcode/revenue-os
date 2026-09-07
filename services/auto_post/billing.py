"""Durable tenant-owned billing intents; Stripe is the subscription authority."""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import select, text

from ...models import Subscription, WebhookEvent
from ..audit_helpers import record_audit

PRODUCT = "active_outreach"
PRICE_CENTS = 200000


class BillingError(ValueError):
    pass


async def has_entitlement(db, tenant_id: str, *, now: datetime | None = None) -> bool:
    if not tenant_id or tenant_id == "__legacy_unassigned__":
        return False
    row = await db.scalar(select(Subscription.id).where(
        Subscription.tenant_id == tenant_id, Subscription.product_key == PRODUCT,
        Subscription.status.in_(["active", "trialing"]),
        Subscription.current_period_end > (now or datetime.now(UTC)),
    ))
    return row is not None


class BillingService:
    def __init__(self, db, gateway, *, price_id: str):
        self.db, self.gateway, self.price_id = db, gateway, price_id

    async def checkout(self, *, tenant_id: str, email: str, success_url: str, cancel_url: str) -> dict:
        if not tenant_id or tenant_id == "__legacy_unassigned__" or not self.price_id.strip():
            raise BillingError("tenant and configured subscription price required")
        await self.db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                              {"scope": "outreach-checkout:" + tenant_id})
        row = await self.db.scalar(select(Subscription).where(
            Subscription.tenant_id == tenant_id, Subscription.product_key == PRODUCT,
            Subscription.status.notin_(["canceled", "expired", "incomplete_expired"]),
        ).with_for_update())
        if row and row.status != "checkout_pending":
            raise BillingError("subscription already exists")
        if row and row.checkout_session_id:
            session = await self.gateway.retrieve_checkout(row.checkout_session_id)
            self._validate_session(row, session)
            if session.get("status") == "complete":
                # Release row/tenant locks before the event handler takes its
                # subscription lock, preserving the webhook lock acquisition order.
                await self.db.commit()
                await self.process_event({"id": "checkout-reconcile:" + session["id"],
                    "type": "checkout.session.completed", "data": {"object": session}})
                raise BillingError("subscription already exists")
            if session.get("status") == "open":
                return {"url": session["url"], "subscription_id": str(row.id)}
            if session.get("status") != "expired":
                raise BillingError("checkout state unavailable")
            row.status = "expired"
            await self.db.flush()  # Release the partial unique key before replacement.
            row = None
        if row is None:
            identifier = uuid4()
            row = Subscription(id=identifier, tenant_id=tenant_id, product_key=PRODUCT,
                customer_email=email, plan=PRODUCT, status="checkout_pending",
                stripe_subscription_id="pending:" + str(identifier), stripe_price_id=self.price_id,
                checkout_success_url=success_url, checkout_cancel_url=cancel_url,
                price_cents=PRICE_CENTS, currency="THB")
            self.db.add(row)
            await self.db.flush()
        await self.db.commit()  # durable idempotency identity before provider operations
        if not row.stripe_customer_id:
            customer = await self.gateway.create_customer(row.customer_email, "outreach-customer:" + str(row.id))
            row.stripe_customer_id = customer["id"]
            await self.db.commit()
        session = await self.gateway.checkout(price_id=row.stripe_price_id,
            customer_id=row.stripe_customer_id, success_url=row.checkout_success_url, cancel_url=row.checkout_cancel_url,
            metadata={"outreach_subscription_id": str(row.id), "tenant_id": tenant_id, "product_key": PRODUCT},
            idempotency_key="outreach-checkout:" + str(row.id))
        row.checkout_session_id, row.checkout_url = session["id"], session["url"]
        # Match webhook lock ordering: subscription row first, then audit chain.
        await self.db.flush()
        await self.db.execute(text("SELECT pg_advisory_xact_lock(74209135)"))
        await record_audit(self.db, event_type="outreach.billing.checkout", message="Subscription checkout created",
                           object_type="subscription", object_id=row.id, metadata={"tenant_id": tenant_id})
        await self.db.commit()
        return {"url": row.checkout_url, "subscription_id": str(row.id)}

    @staticmethod
    def _validate_session(row, session):
        metadata = session.get("metadata") or {}
        if (session.get("customer") != row.stripe_customer_id
                or metadata.get("outreach_subscription_id") != str(row.id)
                or metadata.get("tenant_id") != row.tenant_id
                or metadata.get("product_key") != PRODUCT
                or (row.checkout_session_id and session.get("id") != row.checkout_session_id)):
            raise BillingError("checkout ownership mismatch")

    async def process_event(self, event: dict) -> str:
        """Process only events already authenticated by the API signature verifier.

        Retrieve current subscription state rather than trusting event ordering or
        event-embedded price data. The stored intent binds customer, tenant, price.
        """
        event_id, kind = event.get("id"), event.get("type", "")
        if not isinstance(event_id, str) or not event_id:
            raise BillingError("event identity required")
        await self.db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                              {"scope": "outreach-stripe-event:" + event_id})
        existing = await self.db.scalar(select(WebhookEvent).where(
            WebhookEvent.provider == "stripe_outreach", WebhookEvent.event_id == event_id))
        if existing and existing.processed:
            return "duplicate"
        obj = event.get("data", {}).get("object", {})
        subscription_id = None
        if kind.startswith("customer.subscription."):
            subscription_id = obj.get("id")
        elif kind in {"checkout.session.completed", "checkout.session.expired"}:
            session = await self.gateway.retrieve_checkout(obj["id"])
            try:
                row_id = UUID(session.get("metadata", {})["outreach_subscription_id"])
            except (KeyError, ValueError, TypeError):
                return "ignored"
            # Do not take a row lock before the subscription lock on completion.
            row = await self.db.scalar(select(Subscription).where(Subscription.id == row_id))
            if row is None or row.product_key != PRODUCT:
                raise BillingError("subscription intent missing")
            self._validate_session(row, session)
            if session.get("status") == "expired":
                row = await self.db.scalar(select(Subscription).where(Subscription.id == row_id)
                    .with_for_update().execution_options(populate_existing=True))
                if row.status == "checkout_pending":
                    row.status = "expired"
                    row.checkout_session_id = session["id"]
                await self._record_event(row, existing, event_id, kind)
                return "processed"
            if session.get("status") != "complete":
                return "ignored"
            subscription_id = session.get("subscription")
        elif kind.startswith("invoice."):
            subscription_id = obj.get("subscription") or obj.get("parent", {}).get("subscription_details", {}).get("subscription")
        if not subscription_id:
            return "ignored"
        await self.db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"),
                              {"scope": "outreach-stripe-subscription:" + subscription_id})
        live = await self.gateway.retrieve_subscription(subscription_id)
        metadata = live.get("metadata", {})
        try:
            row_id = UUID(metadata["outreach_subscription_id"])
        except (KeyError, ValueError, TypeError):
            return "ignored"
        row = await self.db.scalar(select(Subscription).where(Subscription.id == row_id).with_for_update())
        if row is None or row.product_key != PRODUCT:
            raise BillingError("subscription intent missing")
        if live.get("id") != subscription_id or live.get("customer") != row.stripe_customer_id or metadata.get("tenant_id") != row.tenant_id:
            raise BillingError("subscription ownership mismatch")
        if row.stripe_subscription_id not in {"pending:" + str(row.id), subscription_id}:
            raise BillingError("subscription identity mismatch")
        items = live.get("items", {}).get("data", [])
        if len(items) != 1:
            raise BillingError("subscription product mismatch")
        item, price = items[0], items[0].get("price", {})
        recurring = price.get("recurring", {})
        if (price.get("id") != row.stripe_price_id or price.get("unit_amount") != PRICE_CENTS
                or price.get("currency", "").lower() != "thb" or item.get("quantity") != 1
                or recurring.get("interval") != "month" or recurring.get("interval_count", 1) != 1):
            raise BillingError("subscription price mismatch")
        status = live.get("status")
        if status not in {"active", "trialing", "past_due", "canceled", "incomplete", "incomplete_expired", "unpaid", "paused"}:
            raise BillingError("subscription status invalid")
        row.status, row.stripe_subscription_id = status, subscription_id
        period_end = item.get("current_period_end") or live.get("current_period_end")
        row.current_period_end = datetime.fromtimestamp(period_end, UTC) if period_end else None
        if status == "canceled":
            row.canceled_at = datetime.now(UTC)
        await self._record_event(row, existing, event_id, kind)
        return "processed"

    async def _record_event(self, row, existing, event_id, kind):
        if existing is None:
            existing = WebhookEvent(provider="stripe_outreach", event_id=event_id,
                                    event_type=kind, payload={"subscription_id": row.stripe_subscription_id})
            self.db.add(existing)
        existing.processed, existing.processed_at, existing.status = True, datetime.now(UTC), "processed"
        await self.db.execute(text("SELECT pg_advisory_xact_lock(74209135)"))
        await record_audit(self.db, event_type="outreach.billing.updated", message="Subscription state synchronized",
                           object_type="subscription", object_id=row.id,
                           metadata={"tenant_id": row.tenant_id, "status": row.status, "event_id": event_id})
        await self.db.commit()
