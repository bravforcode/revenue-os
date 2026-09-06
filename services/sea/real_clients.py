"""services/sea/real_clients.py — unified real-mode factory for SDK clients.

The Phase 5+ architecture has two modes for each external integration:

  MOCK MODE (default): no real network call. The mock clients in
    services/sea/{shopify_oauth,payment_quota,vault}_*.py return
    deterministic fixtures. The app boots and tests pass with no
    credentials set.

  REAL MODE (when the operator sets the right env vars): the SDK
    clients in services/sea/{shopify_sdk,stripe_sdk,vault_sdk}.py
    wrap the official Python packages (httpx for Shopify, `stripe`
    for Stripe, `hvac` for Vault). Network calls happen.

The flip from mock to real is decided PER-INTEGRATION by the
respective `*_sdk.py` module's `_is_real_*()` predicate (which
checks the env vars). This module just provides a single
`is_real_mode(integration: str) -> bool` helper for the dashboard
to surface "live mode" status, and a `safe_get_*_client()` family
that wraps each real-mode accessor with a `try/except Misconfigured`
to make the surface uniform.

Usage:
    from revenue_os.services.sea.real_clients import (
        is_real_mode, RealModeStatus, summarize_real_mode,
    )

    status = summarize_real_mode()  # {"shopify": "mock", "stripe": "real", ...}
    if is_real_mode("stripe"):
        client = get_stripe_client_real(secret_key)  # raises on failure
"""
from __future__ import annotations

import os
from typing import Any

# ── Per-integration predicates ───────────────────────────────────────


def _is_shopify_real() -> bool:
    """Real Shopify = both API key + secret set (not just the
    read-scope allowlist in .env). The mock OAuth client is used
    otherwise."""
    key = os.getenv("SHOPIFY_API_KEY", "").strip()
    secret = os.getenv("SHOPIFY_API_SECRET", "").strip()
    return bool(key) and bool(secret)


def _is_stripe_real() -> bool:
    """Real Stripe = a non-placeholder sk_test_* or sk_live_* key.

    The mock is used when the key is empty, the Phase 5 placeholder
    'sk_test_xxx', or otherwise unrecognizable."""
    from revenue_os.services.sea.stripe_sdk import _is_real_key

    return _is_real_key(os.getenv("STRIPE_SECRET_KEY", ""))


def _is_vault_real() -> bool:
    """Real Vault = a real https:// (or http://) URL with a token.

    The EnvBackend fallback is used when the address is the dev
    placeholder (http://localhost:8200) or empty."""
    from revenue_os.services.sea.vault_sdk import _is_real_addr

    addr = os.getenv("VAULT_ADDR", "").strip()
    if not _is_real_addr(addr):
        return False
    return bool(os.getenv("VAULT_TOKEN", "").strip())


def _is_anthropic_real() -> bool:
    """Anthropic = sk-ant-* with at least 20 chars of entropy."""
    key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    return key.startswith("sk-ant-") and len(key) >= 20


def _is_resend_real() -> bool:
    """Resend = re_* with at least 10 chars of entropy."""
    key = os.getenv("RESEND_API_KEY", "").strip()
    return key.startswith("re_") and len(key) >= 10


# Registry for summarize_real_mode() and the dashboard.
PREDICATES: dict[str, Any] = {
    "shopify": _is_shopify_real,
    "stripe": _is_stripe_real,
    "vault": _is_vault_real,
    "anthropic": _is_anthropic_real,
    "resend": _is_resend_real,
}


def is_real_mode(integration: str) -> bool:
    """Return True iff the named integration is in real (network-calling) mode.

    `integration` is one of: 'shopify', 'stripe', 'vault', 'anthropic', 'resend'.
    Unknown names return False (safe default — never accidentally call a real API).
    """
    pred = PREDICATES.get(integration)
    if pred is None:
        return False
    return pred()


def summarize_real_mode() -> dict[str, str]:
    """Return a dict mapping each known integration to 'real' or 'mock'.

    Used by GET /api/sea/reports/real_mode to surface the dashboard
    status banner ("3 of 5 integrations live; Stripe is in mock mode").
    """
    return {
        name: "real" if is_real_mode(name) else "mock"
        for name in PREDICATES
    }


# ── Safe accessors that raise the right error class ──────────────────


def safe_get_stripe_client(secret_key: str) -> Any:
    """Wrap stripe_sdk.get_stripe_client in a uniform Misconfigured handler.

    The caller (e.g. api/sea/payments.py:create_checkout_session) gets
    a clear exception type to translate to HTTP 503 ("payment provider
    is in mock mode; cannot accept live requests") or to a 402/500
    depending on intent.
    """
    from revenue_os.services.sea.stripe_sdk import (
        StripeMisconfigured,
        get_stripe_client,
    )

    try:
        return get_stripe_client(secret_key)
    except StripeMisconfigured as exc:
        raise StripeMisconfigured(
            f"Stripe is in mock mode; the requested real-mode call is "
            f"refused. Set STRIPE_SECRET_KEY to a real sk_test_* or "
            f"sk_live_* value. Detail: {exc}"
        ) from exc


def safe_get_vault_client(*, addr: str | None = None, token: str | None = None) -> Any:
    """Wrap vault_sdk.get_vault_client in a uniform Misconfigured handler."""
    from revenue_os.services.sea.vault_sdk import (
        VaultMisconfigured,
        get_vault_client,
    )

    try:
        return get_vault_client(addr=addr, token=token)
    except VaultMisconfigured as exc:
        raise VaultMisconfigured(
            f"Vault is in mock mode; the requested real-mode call is "
            f"refused. Set VAULT_ADDR to a real https:// URL and "
            f"VAULT_TOKEN to a valid AppRole token. Detail: {exc}"
        ) from exc


def safe_get_shopify_client(config: Any) -> Any:
    """Construct a real ShopifyClient iff credentials look real.

    The Shopify SDK is a thin httpx wrapper (no extra package), so the
    "mock vs real" check is just on the config: if SHOPIFY_API_KEY is
    set, the OAuth flow is real; otherwise the caller should use the
    mock from services/sea/shopify_oauth.py.
    """
    from revenue_os.services.sea.shopify_sdk import (
        ShopifyClient,
    )

    if not _is_shopify_real():
        raise RuntimeError(
            "Shopify is in mock mode; the requested real-mode call is "
            "refused. Set SHOPIFY_API_KEY + SHOPIFY_API_SECRET in the "
            "environment."
        )
    return ShopifyClient(config)


__all__ = [
    "PREDICATES",
    "is_real_mode",
    "summarize_real_mode",
    "safe_get_stripe_client",
    "safe_get_vault_client",
    "safe_get_shopify_client",
]
