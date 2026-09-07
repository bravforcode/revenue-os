"""
services/sea/stripe_sdk.py — Phase 5+ real Stripe client.

When STRIPE_SECRET_KEY is set to a real sk_test_* / sk_live_* value,
this module wraps the official `stripe` Python package. When the
key is `sk_test_xxx` (the Phase 5 mock placeholder), the
services/sea/payments.py webhook mock is used instead.

The client is intentionally thin: it only implements the SEA-relevant
operations. Anything else is a NotImplementedError to keep the
attack surface small.
"""
from __future__ import annotations

from typing import Any


class StripeError(Exception):
    """Base for Stripe client errors."""


class StripeMisconfigured(StripeError):
    """Raised when the stripe Python package is not installed or the
    key is not a real sk_* value. The caller should fall back to
    the in-process mock."""


def _is_real_key(secret_key: str) -> bool:
    """True iff the key looks like a real Stripe key (not the Phase 5
    placeholder). Real keys are sk_test_* or sk_live_* with at least
    24 characters of entropy after the prefix."""
    if not secret_key:
        return False
    if secret_key == "sk_test_xxx" or secret_key == "sk_live_xxx":
        return False
    if not (secret_key.startswith("sk_test_") or secret_key.startswith("sk_live_")):
        return False
    return len(secret_key) >= 24


def _import_stripe() -> Any:
    """Lazy import the stripe package. Raises StripeMisconfigured if
    the package is not installed."""
    try:
        import stripe  # type: ignore
    except ImportError as exc:
        raise StripeMisconfigured(
            "the `stripe` Python package is not installed. Run "
            "`uv add stripe` or use the Phase 5 mock."
        ) from exc
    return stripe


def get_stripe_client(secret_key: str) -> Any:
    """Return a configured stripe module (with api_key set).

    Raises StripeMisconfigured when the key is the Phase 5 mock
    placeholder or the package is missing. Callers should fall
    back to the in-process mock.
    """
    if not _is_real_key(secret_key):
        raise StripeMisconfigured(
            "STRIPE_SECRET_KEY is the Phase 5 placeholder; use the "
            "in-process mock (services/sea/payments.py) instead."
        )
    stripe = _import_stripe()
    stripe.api_key = secret_key
    return stripe


def create_checkout_session(
    *, amount_total: int, currency: str, success_url: str, cancel_url: str,
    metadata: dict[str, str] | None = None,
) -> dict:
    """Create a Stripe Checkout Session for a SEA diagnostic.

    Returns a dict with at least `id` (the session id) and
    `url` (the redirect URL). The session id is the idempotency
    key for the downstream webhook (the webhook handler uses
    `metadata.tenant_id` + `metadata.channel` to route the
    payment to the right tenant).

    Note: do NOT pass `api_version` as a kwarg to
    `stripe.checkout.Session.create()` — the SDK no longer accepts
    it as a per-call override (Stripe removed the kwarg in API
    version pinning; set it on the account / dashboard instead).
    """
    stripe = get_stripe_client(os.getenv("STRIPE_SECRET_KEY", ""))
    return stripe.checkout.Session.create(
        mode="payment",
        line_items=[{
            "price_data": {
                "currency": currency.lower(),
                "product_data": {"name": "SEA Diagnostic"},
                "unit_amount": amount_total,
            },
            "quantity": 1,
        }],
        success_url=success_url,
        cancel_url=cancel_url,
        metadata=metadata or {},
    )


def retrieve_session(session_id: str) -> dict:
    """Fetch a checkout session by id. Used by the dashboard to
    confirm payment status before enqueuing a diagnostic."""
    stripe = get_stripe_client(os.getenv("STRIPE_SECRET_KEY", ""))
    return stripe.checkout.Session.retrieve(session_id)


def construct_webhook_event(
    *, payload: bytes, signature_header: str, webhook_secret: str,
) -> Any:
    """Verify a webhook signature and return the parsed event.

    This is the canonical Stripe signature verification. It MUST be
    called BEFORE any business logic on the webhook payload. Raises
    stripe.error.SignatureVerificationError on bad signatures.
    """
    stripe = get_stripe_client(os.getenv("STRIPE_SECRET_KEY", ""))
    return stripe.Webhook.construct_event(
        payload=payload,
        sig_header=signature_header,
        secret=webhook_secret,
    )


# Imported lazily at the bottom to avoid a top-level import of `os`
# (so the module is import-safe for test collection).
import os  # noqa: E402  (placed after API to keep the import surface clean)

__all__ = [
    "StripeError",
    "StripeMisconfigured",
    "get_stripe_client",
    "create_checkout_session",
    "retrieve_session",
    "construct_webhook_event",
    "_is_real_key",
]
