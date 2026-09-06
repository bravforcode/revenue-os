"""DB-free tests for POST /api/sea/payments/checkout (live money-in).

The handler takes only a Pydantic body (no db/quota deps), so tests
call it directly — no ASGI dispatch, no DB, no network. The Stripe
SDK call is monkeypatched on both module identities.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from revenue_os.api.sea.payments import (
    CheckoutRequest,
    create_checkout,
)


def _body(**over) -> CheckoutRequest:
    base = {
        "tier": "diagnostic",
        "tenant_id": "t-1",
        "channel": "shopify",
        "success_url": "https://app.graxia.ai/success",
        "cancel_url": "https://app.graxia.ai/cancel",
    }
    base.update(over)
    return CheckoutRequest(**base)


def _patch_sdk(monkeypatch, fn):
    for mod_path in (
        "revenue_os.services.sea.stripe_sdk",
        "graxia.packages.revenue_os.services.sea.stripe_sdk",
    ):
        try:
            mod = __import__(mod_path, fromlist=["create_checkout_session"])
            monkeypatch.setattr(mod, "create_checkout_session", fn)
        except Exception:
            pass


class TestCheckoutValidation:
    @pytest.mark.asyncio
    async def test_unknown_tier_400(self):
        with pytest.raises(HTTPException) as ei:
            await create_checkout(_body(tier="enterprise"))
        assert ei.value.status_code == 400
        assert "unknown tier" in ei.value.detail

    @pytest.mark.asyncio
    async def test_bad_cycle_400(self):
        with pytest.raises(HTTPException) as ei:
            await create_checkout(_body(billing_cycle="weekly"))
        assert ei.value.status_code == 400

    @pytest.mark.asyncio
    async def test_missing_tenant_400(self):
        with pytest.raises(HTTPException) as ei:
            await create_checkout(_body(tenant_id="  "))
        assert ei.value.status_code == 400

    @pytest.mark.asyncio
    async def test_missing_channel_400(self):
        with pytest.raises(HTTPException) as ei:
            await create_checkout(_body(channel=""))
        assert ei.value.status_code == 400

    @pytest.mark.asyncio
    async def test_non_https_urls_400(self):
        with pytest.raises(HTTPException) as ei:
            await create_checkout(_body(success_url="http://evil.test/x"))
        assert ei.value.status_code == 400
        assert "https://" in ei.value.detail

    def test_client_cannot_supply_amount(self):
        """The request model has NO amount field — prices are server-side."""
        assert "amount" not in CheckoutRequest.model_fields
        assert "amount_total" not in CheckoutRequest.model_fields
        assert "amount_minor" not in CheckoutRequest.model_fields


class TestCheckoutLive:
    @pytest.mark.asyncio
    async def test_misconfigured_sdk_503(self, monkeypatch):
        from revenue_os.services.sea.stripe_sdk import StripeMisconfigured

        def _raise(**kwargs):
            raise StripeMisconfigured("no real key")

        _patch_sdk(monkeypatch, _raise)
        with pytest.raises(HTTPException) as ei:
            await create_checkout(_body())
        assert ei.value.status_code == 503
        assert "STRIPE_SECRET_KEY" in ei.value.detail

    @pytest.mark.asyncio
    async def test_success_diagnostic_monthly(self, monkeypatch):
        captured = {}

        def _fake(**kwargs):
            captured.update(kwargs)
            return {"id": "cs_test_123", "url": "https://checkout.stripe.com/pay/cs_test_123"}

        _patch_sdk(monkeypatch, _fake)
        out = await create_checkout(_body())
        assert out.url == "https://checkout.stripe.com/pay/cs_test_123"
        assert out.session_id == "cs_test_123"
        assert out.tier == "diagnostic"
        assert out.amount_minor == 490000  # 4,900 THB in satang
        assert out.currency == "THB"
        # Webhook routing metadata present.
        assert captured["metadata"]["tenant_id"] == "t-1"
        assert captured["metadata"]["channel"] == "shopify"
        assert captured["metadata"]["tier"] == "diagnostic"
        assert captured["amount_total"] == 490000
        assert captured["currency"] == "thb"

    @pytest.mark.asyncio
    async def test_success_pilot_annual_discount(self, monkeypatch):
        def _fake(**kwargs):
            return {"id": "cs_test_annual", "url": "https://checkout.stripe.com/pay/x"}

        _patch_sdk(monkeypatch, _fake)
        out = await create_checkout(_body(tier="pilot", billing_cycle="annual"))
        # 29,000 x 12 x 0.83 = 288,840 THB -> satang
        assert out.amount_minor == 28884000
        assert out.billing_cycle == "annual"

    @pytest.mark.asyncio
    async def test_stripe_error_502(self, monkeypatch):
        def _raise(**kwargs):
            raise RuntimeError("card network down")

        _patch_sdk(monkeypatch, _fake := _raise)
        with pytest.raises(HTTPException) as ei:
            await create_checkout(_body())
        assert ei.value.status_code == 502

    @pytest.mark.asyncio
    async def test_session_without_url_502(self, monkeypatch):
        _patch_sdk(monkeypatch, lambda **kwargs: {"id": "cs_nourl"})
        with pytest.raises(HTTPException) as ei:
            await create_checkout(_body())
        assert ei.value.status_code == 502
