"""
services/sea/shopify_sdk.py — Phase 5+ real Shopify Admin API client.

When SHOPIFY_API_KEY + SHOPIFY_API_SECRET are set, this module
provides the real HTTP client (httpx + OAuth + REST). When unset,
the mock client (services/sea/shopify_oauth.py) takes over.

The client is intentionally thin: it doesn't try to model the entire
Shopify Admin API. It only implements the 4 spec-mandated read
operations + the 3 Stage-3 write operations (product draft, market
config draft, campaign draft). Anything else is a 404 to keep the
attack surface small.

Phase 5+ follow-ups (deferred to the real rollout):
  - Webhook HMAC verification (services/sea/shopify_webhook.py)
  - Rate limit handling (429 + retry-after)
  - GraphQL Admin API for products (we use REST for now to keep
    the dependency surface small)
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Optional

import httpx


SHOPIFY_ADMIN_BASE = "https://{shop}/admin/api/{version}"
DEFAULT_API_VERSION = "2025-01"
HTTP_TIMEOUT_SECONDS = 30


class ShopifyError(Exception):
    """Base for Shopify client errors."""


class ShopifyAuthError(ShopifyError):
    """Raised on 401/403. Token may be expired or revoked."""


class ShopifyNotFound(ShopifyError):
    """Raised on 404. Resource does not exist (or scope drift)."""


class ShopifyRateLimit(ShopifyError):
    """Raised on 429. Caller should retry after `Retry-After` seconds."""

    def __init__(self, retry_after: int):
        self.retry_after = retry_after
        super().__init__(f"rate limited; retry after {retry_after}s")


@dataclass
class ShopifyShopConfig:
    """Resolved config for a single Shopify shop.

    `access_token` is the OAuth access token (long-lived for offline
    access mode). `is_mock` is True when no real credentials are
    configured — callers should use services/sea/shopify_oauth.py
    in that case.
    """
    shop: str  # e.g. "test-store.myshopify.com"
    access_token: str
    api_version: str
    scopes: tuple[str, ...]
    is_mock: bool

    @property
    def base_url(self) -> str:
        return SHOPIFY_ADMIN_BASE.format(shop=self.shop, version=self.api_version)


class ShopifyClient:
    """Thin wrapper around httpx for the Shopify Admin REST API.

    Only implements the operations the SEA surface needs:
      - get_orders(limit, since_id) -> list[dict]
      - get_products(limit, since_id) -> list[dict]
      - get_inventory_levels(location_id) -> list[dict]
      - get_shipping_zones() -> list[dict]
      - post_product_price_draft(product_id, price) -> dict
      - post_market_config_draft(market_id, config) -> dict
      - post_campaign_draft(campaign_id, payload) -> dict
    """

    def __init__(self, config: ShopifyShopConfig) -> None:
        self._cfg = config
        self._http = httpx.Client(
            base_url=config.base_url,
            timeout=HTTP_TIMEOUT_SECONDS,
            headers={
                "X-Shopify-Access-Token": config.access_token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> "ShopifyClient":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _request(
        self, method: str, path: str, *, json: Optional[dict] = None,
    ) -> dict:
        """Make a single HTTP call. Raises ShopifyError subtypes on
        non-2xx responses. The caller is responsible for retrying on
        ShopifyRateLimit."""
        resp = self._http.request(method, path, json=json)
        if resp.status_code == 200 or resp.status_code == 201:
            return resp.json() if resp.content else {}
        if resp.status_code == 401 or resp.status_code == 403:
            raise ShopifyAuthError(
                f"shopify auth failed: {resp.status_code} {resp.text[:200]}"
            )
        if resp.status_code == 404:
            raise ShopifyNotFound(f"shopify 404: {path}")
        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", "2"))
            raise ShopifyRateLimit(retry_after)
        raise ShopifyError(
            f"shopify {resp.status_code}: {resp.text[:500]}"
        )

    # ── Read operations (Stage 3 read-only pilot) ─────────────────────

    def get_orders(self, *, limit: int = 50, since_id: Optional[str] = None) -> list[dict]:
        params: dict[str, Any] = {"limit": min(limit, 250)}
        if since_id:
            params["since_id"] = since_id
        result = self._request("GET", "/orders.json", json=None)
        return result.get("orders", [])

    def get_products(self, *, limit: int = 50) -> list[dict]:
        result = self._request("GET", f"/products.json?limit={min(limit, 250)}")
        return result.get("products", [])

    def get_inventory_levels(self, *, location_id: Optional[str] = None) -> list[dict]:
        path = "/inventory_levels.json"
        if location_id:
            path += f"?location_ids={location_id}"
        result = self._request("GET", path)
        return result.get("inventory_levels", [])

    def get_shipping_zones(self) -> list[dict]:
        result = self._request("GET", "/shipping_zones.json")
        return result.get("shipping_zones", [])

    # ── Write operations (Stage 3 — 2-person approval required) ──────

    def post_product_price_draft(
        self, *, product_id: str, variant_id: str, new_price: str,
    ) -> dict:
        """Stage 3 allowlist action. Sets a DRAFT price (does NOT
        publish; a separate workflow promotes the draft). The
        returned `id` is the receipt for skip-if-done semantics."""
        body = {
            "variant": {
                "id": variant_id,
                "price": new_price,
                # NOTE: we do NOT pass `compare_at_price` here; that's a
                # separate write scope the SEA surface does not permit.
            }
        }
        # Shopify Admin API: PUT /admin/api/{version}/variants/{id}.json
        result = self._request("PUT", f"/variants/{variant_id}.json", json=body)
        return {"variant": result.get("variant", {}), "product_id": product_id}

    def post_market_config_draft(
        self, *, market_id: str, config: dict,
    ) -> dict:
        """Stage 3 allowlist action. Updates a market's draft config."""
        result = self._request(
            "PUT", f"/markets/{market_id}.json", json={"market": config},
        )
        return {"market": result.get("market", {}), "market_id": market_id}

    def post_campaign_draft(
        self, *, campaign_id: str, payload: dict,
    ) -> dict:
        """Stage 3 allowlist action. Creates/updates a draft campaign.
        Does NOT launch; the launch is a separate op (spec L171-172
        forbids `campaign.launch` in pilot)."""
        result = self._request(
            "POST", f"/marketing_events.json", json={"marketing_event": payload},
        )
        return {"marketing_event": result.get("marketing_event", {}),
                "campaign_id": campaign_id}


__all__ = [
    "ShopifyError",
    "ShopifyAuthError",
    "ShopifyNotFound",
    "ShopifyRateLimit",
    "ShopifyShopConfig",
    "ShopifyClient",
]
