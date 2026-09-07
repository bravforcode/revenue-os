import hashlib
import hmac
import json
import time

import pytest

from revenue_os.services.auto_post.billing import BillingError
from revenue_os.services.auto_post.stripe_gateway import StripeGateway, verify_event


def test_stripe_signature_required_and_timestamp_checked():
    payload = json.dumps({"id": "evt-1", "type": "customer.subscription.created"}).encode()
    secret = "whsec_test_" + "s"*32
    timestamp = int(time.time())
    digest = hmac.new(secret.encode(), str(timestamp).encode()+b"."+payload, hashlib.sha256).hexdigest()
    assert verify_event(payload, f"t={timestamp},v1={digest}", secret)["id"] == "evt-1"
    with pytest.raises(ValueError):
        verify_event(payload, "", secret)
    with pytest.raises(ValueError):
        verify_event(payload, f"t={timestamp},v1={digest}", "whsec_xxx")
    with pytest.raises(ValueError):
        verify_event(payload+b" ", f"t={timestamp},v1={digest}", secret)


async def test_gateway_price_and_checkout_contract():
    class Prices:
        async def retrieve_async(self, price_id):
            return {"id": price_id, "active": True, "unit_amount": 200000, "currency": "thb",
                    "recurring": {"interval": "month", "interval_count": 1}}
    class Sessions:
        async def create_async(self, params, options):
            assert params["mode"] == "subscription"
            assert params["line_items"] == [{"price": "price-approved", "quantity": 1}]
            assert "payment_method_types" not in params
            assert params["customer"] == "cus-1"
            assert options["idempotency_key"] == "stable"
            return {"id": "cs-1", "url": "https://checkout.stripe.com/test"}
    from types import SimpleNamespace
    client = SimpleNamespace(v1=SimpleNamespace(prices=Prices(), checkout=SimpleNamespace(sessions=Sessions())))
    gateway = StripeGateway(client=client)
    assert (await gateway.checkout(price_id="price-approved", customer_id="cus-1", metadata={},
        success_url="https://app.example.test/ok", cancel_url="https://app.example.test/no",
        idempotency_key="stable"))["id"] == "cs-1"


async def test_gateway_rejects_legacy_9000_price():
    class Prices:
        async def retrieve_async(self, price_id):
            return {"id": price_id, "active": True, "unit_amount": 900000, "currency": "thb",
                    "recurring": {"interval": "month", "interval_count": 1}}

    class Sessions:
        async def create_async(self, params, options):
            raise AssertionError("legacy price must be rejected before checkout creation")

    from types import SimpleNamespace
    client = SimpleNamespace(v1=SimpleNamespace(prices=Prices(), checkout=SimpleNamespace(sessions=Sessions())))
    gateway = StripeGateway(client=client)
    with pytest.raises(BillingError, match="configured price"):
        await gateway.checkout(price_id="price-legacy-9000", customer_id="cus-1", metadata={},
            success_url="https://app.example.test/ok", cancel_url="https://app.example.test/no",
            idempotency_key="stable")


async def test_gateway_rejects_unsafe_redirect():
    with pytest.raises(ValueError):
        await StripeGateway(client=object()).checkout(price_id="price-1", customer_id="cus-1", metadata={},
            success_url="javascript:alert(1)", cancel_url="https://app.example.test/no", idempotency_key="stable")
