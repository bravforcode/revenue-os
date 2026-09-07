"""Real FastAPI billing boundaries with isolated DB and a simulated provider."""
import hashlib
import hmac
import json
import time
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select

from . import test_outreach_billing as billing_tests

migration_database = billing_tests.migration_database
billing_db = billing_tests.billing_db
SECRET = "whsec_test_" + "s" * 32
BODY = {"success_url": "https://app.example.test/success",
        "cancel_url": "https://app.example.test/cancel"}


def signed(event):
    payload = json.dumps(event).encode()
    timestamp = str(int(time.time()))
    digest = hmac.new(SECRET.encode(), timestamp.encode() + b"." + payload, hashlib.sha256).hexdigest()
    return payload, {"Stripe-Signature": f"t={timestamp},v1={digest}"}


@pytest.fixture
async def billing_http(billing_db, monkeypatch):
    from revenue_os.api import deps as auth
    from revenue_os.api import webhooks
    from revenue_os.api.auto_post import billing, deps
    from revenue_os.db import get_db
    from revenue_os.services import auth_service

    gateway = billing_tests.Gateway()
    user = {"id": "owner", "email": "owner@example.test", "role": "admin", "is_active": True}

    async def lookup(identifier):
        return user if identifier == user["id"] else None

    async def not_revoked(_):
        return False

    async def database():
        try:
            yield billing_db
            await billing_db.commit()
        except Exception:
            await billing_db.rollback()
            raise

    monkeypatch.setattr(auth, "get_user_by_id", lookup)
    monkeypatch.setattr(auth, "is_token_revoked", not_revoked)
    monkeypatch.setattr(auth_service, "JWT_SECRET", "billing-test-key-" + "s" * 32)
    monkeypatch.setattr(billing, "StripeGateway", lambda: gateway)
    monkeypatch.setenv("OUTREACH_STRIPE_PRICE_ID", "price-approved")
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", SECRET)
    app = FastAPI()
    app.include_router(billing.router)
    app.include_router(webhooks.router, prefix="/api/webhooks")
    app.dependency_overrides[deps.db_session] = database
    app.dependency_overrides[get_db] = database
    token = auth_service.create_access_token(user["id"], user["email"], user["role"])
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        yield client, gateway, user, {"Authorization": "Bearer " + token}


async def test_checkout_auth_membership_and_tenant_boundary(billing_http, billing_db):
    from revenue_os.models import Subscription, TenantMembership

    client, gateway, user, headers = billing_http
    path = "/api/auto-post/billing/checkout"
    assert (await client.post(path, json=BODY)).status_code == 401
    assert (await client.post(path, json=BODY, headers={"Authorization": "Bearer invalid"})).status_code == 401
    assert (await client.post(path, json=BODY, headers=headers)).status_code == 403
    member = TenantMembership(tenant_id="one", user_id="owner", role="viewer",
        created_at=datetime.now(UTC), updated_at=datetime.now(UTC))
    billing_db.add(member)
    await billing_db.commit()
    assert (await client.post(path, json=BODY, headers=headers)).status_code == 403
    member = await billing_db.scalar(select(TenantMembership))
    member.role = "tenant_owner"
    await billing_db.commit()
    user["tenant_id"] = "two"
    assert (await client.post(path, json=BODY, headers=headers)).status_code == 403
    user.pop("tenant_id")
    assert (await client.post(path, json=BODY | {"tenant_id": "two"}, headers=headers)).status_code == 422
    response = await client.post(path, json=BODY, headers=headers | {"X-Tenant-ID": "two"})
    assert response.status_code == 200, response.text
    assert gateway.calls[-1][1]["metadata"]["tenant_id"] == "one"
    assert (await billing_db.scalar(select(Subscription))).tenant_id == "one"
    user["role"] = "viewer"
    assert (await client.post(path, json=BODY, headers=headers)).status_code == 403
    status = (await client.get("/api/auto-post/billing/status", headers=headers)).json()
    assert status == {"product": "active_outreach", "monthly_thb": 2000, "entitled": False}


@pytest.mark.parametrize("path", ["/api/auto-post/billing/webhook", "/api/webhooks/stripe"])
async def test_signed_expiration_ingress_and_replay(path, billing_http, billing_db):
    from revenue_os.models import Subscription
    from revenue_os.services.auto_post.billing import BillingService

    client, gateway, _, _ = billing_http
    service = BillingService(billing_db, gateway, price_id="price-approved")
    await service.checkout(tenant_id="one", email="owner@example.test", **BODY)
    session = next(iter(gateway.sessions.values()))
    session["status"] = "expired"
    event = {"id": "evt-expiry", "type": "checkout.session.expired", "data": {"object": session}}
    payload, signature = signed(event)
    assert (await client.post(path, content=payload)).status_code == 400
    assert (await client.post(path, content=payload + b" ", headers=signature)).status_code == 400
    assert (await billing_db.scalar(select(Subscription))).status == "checkout_pending"
    response = await client.post(path, content=payload, headers=signature)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "processed"
    assert (await billing_db.scalar(select(Subscription))).status == "expired"
    assert (await client.post(path, content=payload, headers=signature)).json()["status"] == "duplicate"
    replacement = await service.checkout(tenant_id="one", email="owner@example.test", **BODY)
    assert replacement["url"] != session["url"]


async def test_canonical_legacy_checkout_still_reaches_order_processor(billing_http, monkeypatch):
    from revenue_os.api import webhooks

    client, gateway, _, _ = billing_http
    session = {"id": "cs-legacy", "status": "complete", "metadata": {}, "subscription": None}
    gateway.sessions["legacy"] = session
    received = []

    async def order_processor(value, db):
        received.append(value["id"])

    monkeypatch.setattr(webhooks.webhook_processor, "process_stripe_checkout_completed", order_processor)
    payload, headers = signed({"id": "evt-legacy", "type": "checkout.session.completed",
        "data": {"object": session}})
    response = await client.post("/api/webhooks/stripe", content=payload, headers=headers)
    assert response.status_code == 200, response.text
    assert received == ["cs-legacy"]


@pytest.mark.parametrize("path", ["/api/auto-post/billing/webhook", "/api/webhooks/stripe"])
async def test_completed_checkout_ownership_and_period_expiry(path, billing_http, billing_db):
    from revenue_os.services.auto_post.billing import BillingService, has_entitlement

    client, gateway, _, _ = billing_http
    await BillingService(billing_db, gateway, price_id="price-approved").checkout(
        tenant_id="one", email="owner@example.test", **BODY)
    session = next(iter(gateway.sessions.values()))
    session.update(status="complete", subscription="sub-completed")
    period_end = datetime.now(UTC) + timedelta(days=30)
    gateway.subscription = {"id": "sub-completed", "customer": "cus-wrong", "status": "active",
        "metadata": session["metadata"], "items": {"data": [{"price": {
            "id": "price-approved", "unit_amount": 200000, "currency": "thb",
            "recurring": {"interval": "month", "interval_count": 1}}, "quantity": 1,
            "current_period_end": int(period_end.timestamp())}]}}
    payload, headers = signed({"id": "evt-completed", "type": "checkout.session.completed",
        "data": {"object": session}})
    assert (await client.post(path, content=payload, headers=headers)).status_code == 409
    assert not await has_entitlement(billing_db, "one")
    gateway.subscription["customer"] = "cus-test"
    response = await client.post(path, content=payload, headers=headers)
    assert response.status_code == 200, response.text
    assert await has_entitlement(billing_db, "one")
    assert not await has_entitlement(billing_db, "two")
    assert not await has_entitlement(billing_db, "one", now=period_end + timedelta(seconds=1))
