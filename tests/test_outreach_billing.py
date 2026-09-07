import asyncio
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from revenue_os.models import Subscription
from revenue_os.services.auto_post.billing import BillingError, BillingService, has_entitlement

from . import test_migration_baseline as migration_helpers

migration_database = migration_helpers.migration_database


class Gateway:
    def __init__(self):
        self.calls = []
        self.subscription = None
        self.sessions = {}

    async def create_customer(self, email, key):
        self.calls.append(("customer", email, key))
        return {"id": "cus-test"}

    async def checkout(self, **kwargs):
        self.calls.append(("checkout", kwargs))
        key = kwargs["idempotency_key"]
        if key not in self.sessions:
            suffix = "" if not self.sessions else str(len(self.sessions))
            self.sessions[key] = {"id": "cs-test" + suffix,
                "url": "https://checkout.stripe.com/test" + suffix,
                "status": "open", "customer": kwargs["customer_id"],
                "metadata": kwargs["metadata"], "subscription": None,
                "expires_at": int((datetime.now(UTC) + timedelta(hours=24)).timestamp())}
        return self.sessions[key]

    async def retrieve_checkout(self, session_id):
        return next(value for value in self.sessions.values() if value["id"] == session_id)

    async def retrieve_subscription(self, subscription_id):
        return self.subscription


@pytest.fixture
async def billing_db(migration_database):
    url, _ = migration_database
    migration_helpers.upgrade(url, "head")
    engine = create_async_engine(url)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        yield db
    await engine.dispose()


async def test_checkout_uses_server_price_and_durable_pending_row(billing_db):
    gateway = Gateway()
    service = BillingService(billing_db, gateway, price_id="price-approved")
    result = await service.checkout(tenant_id="merchant-a", email="owner@example.test",
        success_url="https://app.example.test/success", cancel_url="https://app.example.test/billing")
    assert result["url"] == "https://checkout.stripe.com/test"
    call = gateway.calls[-1][1]
    assert call["price_id"] == "price-approved"
    assert call["customer_id"] == "cus-test"
    assert call["metadata"]["tenant_id"] == "merchant-a"
    subscription = await billing_db.scalar(select(Subscription).where(Subscription.tenant_id == "merchant-a"))
    assert subscription.price_cents == 200000
    assert not await has_entitlement(billing_db, "merchant-a")
    again = await service.checkout(tenant_id="merchant-a", email="owner@example.test",
        success_url="https://app.example.test/success", cancel_url="https://app.example.test/billing")
    assert again == result and len(gateway.calls) == 2


async def test_verified_subscription_lifecycle_and_replay(billing_db):
    gateway = Gateway()
    service = BillingService(billing_db, gateway, price_id="price-approved")
    result = await service.checkout(tenant_id="merchant-a", email="owner@example.test",
        success_url="https://app.example.test/success", cancel_url="https://app.example.test/billing")
    gateway.subscription = {"id": "sub-test", "customer": "cus-test", "status": "active",
        "metadata": {"outreach_subscription_id": result["subscription_id"], "tenant_id": "merchant-a"},
        "items": {"data": [{"price": {"id": "price-approved", "unit_amount": 200000,
            "currency": "thb", "recurring": {"interval": "month", "interval_count": 1}},
            "quantity": 1, "current_period_end": int((datetime.now(UTC)+timedelta(days=30)).timestamp())}]}}
    event = {"id": "evt-1", "type": "customer.subscription.created", "data": {"object": {"id": "sub-test"}}}
    assert await service.process_event(event) == "processed"
    assert await has_entitlement(billing_db, "merchant-a")
    assert not await has_entitlement(billing_db, "merchant-b")
    assert await service.process_event(event) == "duplicate"
    gateway.subscription["status"] = "past_due"
    assert await service.process_event({**event, "id": "evt-2", "type": "customer.subscription.updated"}) == "processed"
    assert not await has_entitlement(billing_db, "merchant-a")


async def test_foreign_customer_or_price_cannot_enable_subscription(billing_db):
    gateway = Gateway()
    service = BillingService(billing_db, gateway, price_id="price-approved")
    result = await service.checkout(tenant_id="merchant-a", email="owner@example.test",
        success_url="https://app.example.test/success", cancel_url="https://app.example.test/billing")
    gateway.subscription = {"id": "sub-wrong", "customer": "cus-foreign", "status": "active",
        "metadata": {"outreach_subscription_id": result["subscription_id"], "tenant_id": "merchant-a"},
        "items": {"data": [{"price": {"id": "price-wrong"}}]}}
    with pytest.raises(BillingError):
        await service.process_event({"id": "evt-wrong", "type": "customer.subscription.created", "data": {"object": {"id": "sub-wrong"}}})
    await billing_db.rollback()
    assert not await has_entitlement(billing_db, "merchant-a")


@pytest.mark.parametrize("lost_operation", ["customer", "checkout"])
async def test_checkout_retry_freezes_provider_parameters(billing_db, lost_operation):
    class LostResponse(Gateway):
        customer_email = None
        failed = False

        async def create_customer(self, email, key):
            if self.customer_email is not None:
                assert email == self.customer_email, "idempotency parameters changed"
            self.customer_email = email
            result = await super().create_customer(email, key)
            if lost_operation == "customer" and not self.failed:
                self.failed = True
                raise TimeoutError("response lost")
            return result

        async def checkout(self, **kwargs):
            previous = [call[1] for call in self.calls if call[0] == "checkout"]
            if previous:
                assert kwargs == previous[0], "idempotency parameters changed"
            result = await super().checkout(**kwargs)
            if lost_operation == "checkout" and not self.failed:
                self.failed = True
                raise TimeoutError("response lost")
            return result

    gateway = LostResponse()
    service = BillingService(billing_db, gateway, price_id="price-approved")
    with pytest.raises(TimeoutError):
        await service.checkout(tenant_id="merchant-a", email="first@example.test",
            success_url="https://app.example.test/first", cancel_url="https://app.example.test/cancel")
    await billing_db.rollback()
    result = await service.checkout(tenant_id="merchant-a", email="second@example.test",
        success_url="https://app.example.test/second", cancel_url="https://app.example.test/changed")
    assert result["url"] == "https://checkout.stripe.com/test"
    assert gateway.customer_email == "first@example.test"
    assert gateway.calls[-1][1]["success_url"] == "https://app.example.test/first"


async def test_expired_checkout_can_be_replaced(billing_db):
    gateway = Gateway()
    service = BillingService(billing_db, gateway, price_id="price-approved")
    params = dict(tenant_id="merchant-a", email="owner@example.test",
        success_url="https://app.example.test/success", cancel_url="https://app.example.test/cancel")
    old = await service.checkout(**params)
    next(iter(gateway.sessions.values()))["status"] = "expired"
    replacement = await service.checkout(**params)
    assert replacement["subscription_id"] != old["subscription_id"]
    assert replacement["url"] != old["url"]


async def test_expiration_webhook_reconciles_completed_session_without_replacement(billing_db):
    gateway = Gateway()
    service = BillingService(billing_db, gateway, price_id="price-approved")
    params = dict(tenant_id="merchant-a", email="owner@example.test",
        success_url="https://app.example.test/success", cancel_url="https://app.example.test/cancel")
    result = await service.checkout(**params)
    session = next(iter(gateway.sessions.values()))
    session.update(status="complete", subscription="sub-completed")
    gateway.subscription = {"id": "sub-completed", "customer": "cus-test", "status": "active",
        "metadata": session["metadata"], "items": {"data": [{"price": {
            "id": "price-approved", "unit_amount": 200000, "currency": "thb",
            "recurring": {"interval": "month", "interval_count": 1}}, "quantity": 1,
            "current_period_end": int((datetime.now(UTC) + timedelta(days=30)).timestamp())}]}}
    event = {"id": "evt-expired-stale", "type": "checkout.session.expired",
        "data": {"object": {"id": session["id"], "metadata": session["metadata"]}}}
    assert await service.process_event(event) == "processed"
    assert await has_entitlement(billing_db, "merchant-a")
    with pytest.raises(BillingError, match="already exists"):
        await service.checkout(**params)
    assert len(gateway.sessions) == 1
    assert result["subscription_id"] == str((await billing_db.scalar(select(Subscription))).id)


def test_subscription_model_has_tenant_ownership():
    assert hasattr(Subscription, "tenant_id")
    assert hasattr(Subscription, "product_key")


async def test_distinct_events_serialize_subscription_fetch_before_state_update(billing_db):
    first_fetched = asyncio.Event()
    release_first = asyncio.Event()
    second_fetched = asyncio.Event()

    class ConcurrentGateway(Gateway):
        async def retrieve_subscription(self, subscription_id):
            snapshot = deepcopy(self.subscription)
            if not first_fetched.is_set():
                first_fetched.set()
                await release_first.wait()
            else:
                second_fetched.set()
            return snapshot

    gateway = ConcurrentGateway()
    service = BillingService(billing_db, gateway, price_id="price-approved")
    result = await service.checkout(
        tenant_id="merchant-a", email="owner@example.test",
        success_url="https://app.example.test/success",
        cancel_url="https://app.example.test/billing",
    )
    gateway.subscription = {
        "id": "sub-concurrent", "customer": "cus-test", "status": "active",
        "metadata": {"outreach_subscription_id": result["subscription_id"], "tenant_id": "merchant-a"},
        "items": {"data": [{
            "price": {"id": "price-approved", "unit_amount": 200000,
                      "currency": "thb", "recurring": {"interval": "month", "interval_count": 1}},
            "quantity": 1,
            "current_period_end": int((datetime.now(UTC) + timedelta(days=30)).timestamp()),
        }]},
    }
    event = {"type": "customer.subscription.updated", "data": {"object": {"id": "sub-concurrent"}}}
    sessions = async_sessionmaker(billing_db.bind, expire_on_commit=False)
    async with sessions() as first_db, sessions() as second_db, sessions() as observer:
        second_pid = await second_db.scalar(text("SELECT pg_backend_pid()"))
        first = asyncio.create_task(BillingService(first_db, gateway, price_id="price-approved")
                                    .process_event({**event, "id": "evt-concurrent-first"}))
        second = None
        try:
            await asyncio.wait_for(first_fetched.wait(), timeout=5)
            gateway.subscription["status"] = "past_due"
            second = asyncio.create_task(BillingService(second_db, gateway, price_id="price-approved")
                                         .process_event({**event, "id": "evt-concurrent-second"}))
            # Observe an actual PostgreSQL lock wait, not a timing-based assumption
            # that the second handler has had enough time to reach its fetch.
            async def wait_for_subscription_lock():
                while not second_fetched.is_set():
                    waiting = await observer.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks "
                        "WHERE pid = :pid AND locktype = 'advisory' AND NOT granted)"
                    ), {"pid": second_pid})
                    if waiting:
                        return True
                    await asyncio.sleep(0.01)
                return False

            assert await asyncio.wait_for(wait_for_subscription_lock(), timeout=5)
            assert not second_fetched.is_set()
        finally:
            release_first.set()
            tasks = [first] + ([second] if second is not None else [])
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=10)
        assert second_fetched.is_set()
        status = await observer.scalar(select(Subscription.status).where(
            Subscription.tenant_id == "merchant-a",
        ))
        assert status == "past_due"
        assert not await has_entitlement(observer, "merchant-a")


async def test_checkout_flushes_row_before_taking_global_audit_lock(billing_db):
    provider_done, release_provider = asyncio.Event(), asyncio.Event()

    class PausedGateway(Gateway):
        async def checkout(self, **kwargs):
            result = await super().checkout(**kwargs)
            provider_done.set()
            await release_provider.wait()
            return result

    sessions = async_sessionmaker(billing_db.bind, expire_on_commit=False)
    async with sessions() as checkout_db, sessions() as row_holder, sessions() as observer:
        task = asyncio.create_task(BillingService(checkout_db, PausedGateway(), price_id="price-approved")
            .checkout(tenant_id="merchant-a", email="owner@example.test",
                success_url="https://app.example.test/success", cancel_url="https://app.example.test/cancel"))
        try:
            await asyncio.wait_for(provider_done.wait(), timeout=5)
            await row_holder.scalar(select(Subscription).where(Subscription.tenant_id == "merchant-a").with_for_update())
            release_provider.set()

            async def wait_for_row_update():
                while True:
                    waiting = await observer.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks locks JOIN pg_stat_activity activity USING (pid) "
                        "WHERE activity.datname = current_database() "
                        "AND locks.locktype = 'transactionid' AND NOT locks.granted)"))
                    if waiting:
                        return
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(wait_for_row_update(), timeout=5)
            # A webhook holding the subscription row must still be able to take
            # the audit lock; otherwise checkout holds the reverse dependency.
            assert await row_holder.scalar(text("SELECT pg_try_advisory_xact_lock(74209135)"))
        finally:
            release_provider.set()
            await row_holder.rollback()
            await asyncio.wait_for(task, timeout=10)
