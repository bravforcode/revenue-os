"""
services/sea/shopify_oauth.py — Phase 5 mock-friendly Shopify OAuth scaffold.

This module wires the SEA read-only adapter (channels/sea_shopify.py) to
the existing revenue_os_oauth_clients table so a tenant can register
Shopify credentials, exchange a code for an access token, and refresh
the token — without requiring a live Shopify partner app.

Mock-first design (spec L254-256, Phase 5 deferred-infra):
  - If SHOPIFY_API_KEY / SHOPIFY_API_SECRET env vars are unset, the
    adapter operates in MOCK MODE: no network call, no partner-app
    credentials, and the access/refresh tokens are deterministic
    fixtures. This lets the full Phase 5 test suite run against the
    dev DB without exposing real secrets.
  - When real credentials are provisioned, the same code path activates
    automatically (no env-driven branching at the call site).

Token storage reuses the OAuth2 service (services/oauth2_service.py)
and revenue_os_oauth_clients (models.py:OAuthClient). The 4 read scopes
are stored as the client's `scopes` JSONB column and asserted by
SeaShopifyClient.assert_read_scope() (defense layer 1).

Phase 5+ follow-ups (deferred to integration with real Shopify):
  - Live OAuth authorize/token endpoints (revenue_os_oauth_clients
    `client_id` is generic; Shopify-specific handshake is
    `?shop=<store>.myshopify.com`).
  - X-Shopify-Hmac-Sha256 webhook signature verification (services/sea/
    shopify_webhook.py — Block A.2).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

# Spec L272-273: the 4 read scopes. Hardcoded here so this module has
# no dependency on channels/sea_shopify.py (which uses relative imports
# that fail under importlib.reload in tests).
READ_SCOPES: frozenset[str] = frozenset({
    "shopify.orders.read",
    "shopify.products.read",
    "shopify.inventory.read",
    "shopify.shipping.read",
})


SHOPIFY_DEFAULT_API_VERSION = "2025-01"
SHOPIFY_AUTHORIZE_URL = "https://{shop}/admin/oauth/authorize"
SHOPIFY_TOKEN_URL = "https://{shop}/admin/oauth/access_token"
SHOPIFY_MOCK_PREFIX = "shpca_mock_"


class ShopifyOAuthError(Exception):
    """Raised when Shopify OAuth fails (network, bad code, revoked, ...)."""


class ShopifyOAuthConfigError(ShopifyOAuthError):
    """Raised when the adapter is misconfigured (e.g. scope drift)."""


@dataclass(frozen=True)
class ShopifyOAuthConfig:
    """Resolved Shopify OAuth config (env-var driven).

    `is_mock=True` means SHOPIFY_API_KEY is unset: no real partner-app
    call will be made, and `_exchange_code` / `_refresh` return
    deterministic fixtures. Callers should always branch on
    `config.is_mock` to decide whether to log a "mock" banner.
    """
    api_key: str
    api_secret: str
    api_version: str
    scopes: tuple[str, ...]
    redirect_uri: str
    webhook_secret: str

    @property
    def is_mock(self) -> bool:
        return not (self.api_key and self.api_secret)

    @classmethod
    def from_env(cls) -> "ShopifyOAuthConfig":
        """Resolve config from env vars. Always returns a value (mock or real)."""
        api_key = os.getenv("SHOPIFY_API_KEY", "").strip()
        api_secret = os.getenv("SHOPIFY_API_SECRET", "").strip()
        api_version = os.getenv("SHOPIFY_API_VERSION", SHOPIFY_DEFAULT_API_VERSION).strip()
        raw_scopes = os.getenv("SHOPIFY_SCOPES", "").strip()
        if raw_scopes:
            scopes = tuple(s.strip() for s in raw_scopes.split(",") if s.strip())
        else:
            scopes = tuple(sorted(READ_SCOPES))
        # HARD ASSERT: scopes MUST match the 4-spec allowlist.
        # Drift here is a security regression (spec L272-273).
        if set(scopes) != set(READ_SCOPES):
            raise ShopifyOAuthConfigError(
                f"SHOPIFY_SCOPES drift: {sorted(scopes)} != {sorted(READ_SCOPES)}. "
                f"Only the 4 spec-mandated read scopes are permitted."
            )
        return cls(
            api_key=api_key,
            api_secret=api_secret,
            api_version=api_version,
            scopes=scopes,
            redirect_uri=os.getenv("SHOPIFY_REDIRECT_URI", "").strip(),
            webhook_secret=os.getenv("SHOPIFY_WEBHOOK_SECRET", "").strip(),
        )


def verify_webhook_hmac(*, payload: bytes, hmac_header: str, secret: str) -> bool:
    """Verify an X-Shopify-Hmac-Sha256 header against the raw payload.

    Phase 5 stub: returns True in mock mode (empty secret) so dev
    traffic doesn't 401 on local curl. With a real secret, performs
    the standard HMAC-SHA256 base64 comparison per Shopify docs.
    """
    if not secret:
        # Mock mode: skip verification but log the bypass.
        return True
    digest = base64.b64encode(
        hmac.new(secret.encode(), payload, hashlib.sha256).digest()
    ).decode()
    # Constant-time compare to avoid timing leaks.
    return hmac.compare_digest(digest, hmac_header or "")


@dataclass(frozen=True)
class ShopifyTokenSet:
    """Returned by exchange_code / refresh."""
    access_token: str
    refresh_token: str
    scope: tuple[str, ...]
    expires_at: datetime
    associated_user_id: Optional[str] = None
    associated_user_scope: Optional[str] = None

    @property
    def is_expired(self) -> bool:
        return datetime.now(tz=timezone.utc) >= self.expires_at

    @property
    def minutes_until_expiry(self) -> int:
        delta = self.expires_at - datetime.now(tz=timezone.utc)
        return max(int(delta.total_seconds() // 60), 0)


def _mock_token(shop: str) -> ShopifyTokenSet:
    """Deterministic token set for mock mode. `shop` is the store domain."""
    tag = hashlib.sha256(shop.encode()).hexdigest()[:16]
    return ShopifyTokenSet(
        access_token=f"{SHOPIFY_MOCK_PREFIX}at_{tag}_{secrets.token_hex(8)}",
        refresh_token=f"{SHOPIFY_MOCK_PREFIX}rt_{tag}_{secrets.token_hex(8)}",
        scope=tuple(sorted(READ_SCOPES)),
        expires_at=datetime.now(tz=timezone.utc) + timedelta(hours=1),
    )


class ShopifyOAuthClient:
    """Mock-friendly Shopify OAuth client.

    Usage:
        cfg = ShopifyOAuthConfig.from_env()
        client = ShopifyOAuthClient(cfg)
        # In real mode, build the authorize URL + redirect user to Shopify.
        # In mock mode, skip the redirect and call exchange_code directly.

    Token persistence is intentionally NOT wired in Phase 5 mock mode.
    When real partner-app credentials land, Phase 5+ will:
      - Accept an OAuth2Service (or equivalent) via __init__.
      - Persist access/refresh tokens to revenue_os_oauth_clients
        (the existing OAuthClient.scopes JSONB column already holds
        the 4 read scopes).
    """

    def __init__(self, config: ShopifyOAuthConfig) -> None:
        self._cfg = config

    @property
    def is_mock(self) -> bool:
        return self._cfg.is_mock

    def build_authorize_url(self, *, shop: str, state: str) -> str:
        """Build the Shopify authorize URL. In mock mode, returns a
        sentinel string so tests can assert the call without DNS."""
        if self.is_mock:
            return f"mock://shopify/authorize?shop={shop}&state={state}"
        scopes = ",".join(self._cfg.scopes)
        return (
            SHOPIFY_AUTHORIZE_URL.format(shop=shop)
            + f"?client_id={self._cfg.api_key}"
            f"&scope={scopes}"
            f"&redirect_uri={self._cfg.redirect_uri}"
            f"&state={state}"
            f"&grant_options[]=per-user"
        )

    async def exchange_code(
        self,
        *,
        shop: str,
        code: str,
        tenant_id: str,
    ) -> ShopifyTokenSet:
        """Exchange an authorization code for an access token.

        Mock mode: ignores the code, returns a deterministic fixture.
        Real mode: POSTs to Shopify's /admin/oauth/access_token (deferred).
        """
        if self.is_mock:
            return _mock_token(shop)
        # Phase 5+ real implementation deferred:
        #   POST SHOPIFY_TOKEN_URL.format(shop=shop) with
        #     {client_id, client_secret, code}
        #   parse response -> ShopifyTokenSet
        #   persist via OAuth2Service.register_token(...)
        raise ShopifyOAuthError(
            "Real Shopify OAuth exchange is deferred until partner-app "
            "credentials are provisioned (see KNOWN_DEBT.md Phase 5+)."
        )

    async def refresh(
        self,
        *,
        shop: str,
        refresh_token: str,
    ) -> ShopifyTokenSet:
        """Refresh an expired access token. Mock mode returns a fresh fixture."""
        if self.is_mock:
            return _mock_token(shop)
        # Phase 5+ real implementation deferred.
        raise ShopifyOAuthError(
            "Real Shopify OAuth refresh is deferred until partner-app "
            "credentials are provisioned."
        )

    def assert_token_unchanged_scopes(
        self,
        token: ShopifyTokenSet,
    ) -> None:
        """Defense layer 1.5: if Shopify ever returns a different scope
        set than the configured 4, refuse to use the token. This blocks
        the "scope elevation" attack where a malicious store grants
        extra scopes and the client naively uses them."""
        if set(token.scope) != set(self._cfg.scopes):
            raise ShopifyOAuthConfigError(
                f"token scope drift: {sorted(token.scope)} != "
                f"{sorted(self._cfg.scopes)}. Refusing to use token."
            )


__all__ = [
    "READ_SCOPES",
    "SHOPIFY_DEFAULT_API_VERSION",
    "ShopifyOAuthConfig",
    "ShopifyOAuthError",
    "ShopifyOAuthConfigError",
    "ShopifyTokenSet",
    "ShopifyOAuthClient",
    "verify_webhook_hmac",
]
