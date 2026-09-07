"""Instance-scoped Stripe Billing client; no module-level credential mutation."""
from __future__ import annotations

import hashlib
import os
from urllib.parse import urlsplit

from ..sea.stripe_sdk import _import_stripe
from .billing import PRICE_CENTS, BillingError


def _as_dict(value) -> dict:
    if hasattr(value, "to_dict"):
        value = value.to_dict()
    if not isinstance(value, dict):
        raise BillingError("invalid Stripe response")
    return value


def verify_event(payload: bytes, signature: str, secret: str) -> dict:
    if not secret or len(secret) < 16 or secret.lower().startswith("whsec_xxx") or not signature:
        raise ValueError("Stripe signature configuration required")
    try:
        event = _import_stripe().Webhook.construct_event(payload, signature, secret, tolerance=300)
    except Exception:
        raise ValueError("Stripe signature verification failed") from None
    return _as_dict(event)


def validate_redirect(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise BillingError("HTTPS redirect URL required")
    allowed = {host.strip().lower() for host in os.getenv("OUTREACH_CHECKOUT_HOSTS", "").split(",") if host.strip()}
    if allowed and parsed.hostname.lower() not in allowed:
        raise BillingError("redirect host not allowed")


class StripeGateway:
    def __init__(self, *, client=None):
        if client is None:
            key = os.getenv("STRIPE_SECRET_KEY", "")
            if len(key) < 24 or not key.startswith(("rk_", "sk_")) or key.endswith("xxx"):
                raise BillingError("Stripe billing is not configured")
            client = _import_stripe().StripeClient(key, stripe_version="2026-07-29.dahlia", max_network_retries=0)
        self.client = client

    async def create_customer(self, email: str, key: str) -> dict:
        return _as_dict(await self.client.v1.customers.create_async({"email": email}, {"idempotency_key": key}))

    async def checkout(self, *, price_id: str, customer_id: str, success_url: str,
                       cancel_url: str, metadata: dict, idempotency_key: str) -> dict:
        validate_redirect(success_url)
        validate_redirect(cancel_url)
        price = _as_dict(await self.client.v1.prices.retrieve_async(price_id))
        recurring = price.get("recurring") or {}
        if (not price.get("active") or price.get("unit_amount") != PRICE_CENTS
                or price.get("currency") != "thb" or recurring.get("interval") != "month"
                or recurring.get("interval_count", 1) != 1):
            raise BillingError("configured price must be active THB 2000 monthly")
        suffix = "".join(chr(97 + value % 26) for value in hashlib.sha256(idempotency_key.encode()).digest()[:8])
        return _as_dict(await self.client.v1.checkout.sessions.create_async({
            "mode": "subscription", "customer": customer_id,
            "line_items": [{"price": price_id, "quantity": 1}],
            "success_url": success_url, "cancel_url": cancel_url,
            "metadata": metadata, "subscription_data": {"metadata": metadata},
            "integration_identifier": "active_outreach_" + suffix,
        }, {"idempotency_key": idempotency_key}))

    async def retrieve_subscription(self, subscription_id: str) -> dict:
        return _as_dict(await self.client.v1.subscriptions.retrieve_async(subscription_id))

    async def retrieve_checkout(self, session_id: str) -> dict:
        return _as_dict(await self.client.v1.checkout.sessions.retrieve_async(session_id))
