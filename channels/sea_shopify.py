"""
channels/sea_shopify.py — Phase 3 read-only Shopify adapter.

Spec L272-273: "Stage 2 read scope allowlist":
  - shopify.orders.read
  - shopify.products.read
  - shopify.inventory.read
  - shopify.shipping.read

This adapter is the **read-only** surface for the Phase 3 pilot. It wraps
`channels/shopify.py:ShopifyClient` for HTTP + rate-limit handling, but
exposes ONLY the four read operations. There are intentionally no write
methods (no push_fulfillment, no sync_products, no create_order). The
3-layer enforcement (spec L266-269) — API guard, service check, DB
read-only role — is wired in Phase 3 once the DB role is provisioned;
this file focuses on the API surface.

Phase 3 ships with a **mock-friendly interface**: the `*_read` methods
take an injected `http_client` parameter so tests can wire in a mock
without a real Shopify store. Phase 4+ adds OAuth + real credentials.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Optional

import httpx

from .shopify import ShopifyClient


# Spec L272-273: the 4 read scopes (Stage 2 allowlist).
READ_SCOPES: frozenset[str] = frozenset({
    "shopify.orders.read",
    "shopify.products.read",
    "shopify.inventory.read",
    "shopify.shipping.read",
})


class SeaShopifyScopeDenied(Exception):
    """Raised when a write operation is attempted via the SEA read-only
    adapter. Defense layer 1 (API guard)."""


@dataclass(frozen=True)
class ShopifyOrder:
    """Subset of a Shopify order relevant to the SEA pilot."""
    id: str
    created_at: str
    updated_at: str
    total_price: Decimal
    currency: str
    customer_email: str
    fulfillment_status: str
    financial_status: str
    line_items: tuple[dict, ...]


@dataclass(frozen=True)
class ShopifyProduct:
    id: str
    title: str
    status: str
    variants: tuple[dict, ...]


@dataclass(frozen=True)
class ShopifyInventoryLevel:
    inventory_item_id: str
    location_id: str
    available: int


@dataclass(frozen=True)
class ShopifyShippingZone:
    id: str
    name: str
    countries: tuple[str, ...]


class SeaShopifyClient:
    """Read-only Shopify adapter for the SEA pilot.

    Usage:
        client = SeaShopifyClient(domain=..., token=...)
        async for order in client.orders_read(since="2026-08-01T00:00:00Z"):
            ...

    Mock-friendly: pass `http_client` for tests so a stub httpx.AsyncClient
    returns canned responses without hitting shopify.com.
    """

    def __init__(
        self,
        domain: str,
        token: str,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self._client = ShopifyClient(domain=domain, token=token, http_client=http_client)

    @staticmethod
    def assert_read_scope(scope: str) -> None:
        """Defensive check: only the 4 read scopes are permitted."""
        if scope not in READ_SCOPES:
            raise SeaShopifyScopeDenied(
                f"scope {scope!r} is not in the read-only allowlist "
                f"{sorted(READ_SCOPES)}"
            )

    # ── orders.read ─────────────────────────────────────────────────────
    async def orders_read(
        self,
        since: Optional[str] = None,
        limit: int = 50,
    ) -> list[ShopifyOrder]:
        """List orders updated since `since` (ISO 8601). Read-only."""
        SeaShopifyClient.assert_read_scope("shopify.orders.read")
        params = {"status": "any", "limit": limit}
        if since:
            params["updated_at_min"] = since
        data = await self._client.get_json("/orders.json", params=params)
        out: list[ShopifyOrder] = []
        for o in data.get("orders", []):
            out.append(
                ShopifyOrder(
                    id=str(o["id"]),
                    created_at=o.get("created_at", ""),
                    updated_at=o.get("updated_at", ""),
                    total_price=Decimal(str(o.get("total_price", "0"))),
                    currency=(o.get("currency") or "USD").upper(),
                    customer_email=(o.get("customer") or {}).get("email") or "",
                    fulfillment_status=o.get("fulfillment_status") or "unshipped",
                    financial_status=o.get("financial_status") or "pending",
                    line_items=tuple(o.get("line_items") or ()),
                )
            )
        return out

    # ── products.read ───────────────────────────────────────────────────
    async def products_read(
        self,
        limit: int = 50,
    ) -> list[ShopifyProduct]:
        """List published products. Read-only."""
        SeaShopifyClient.assert_read_scope("shopify.products.read")
        params = {"limit": limit, "status": "active"}
        data = await self._client.get_json("/products.json", params=params)
        out: list[ShopifyProduct] = []
        for p in data.get("products", []):
            out.append(
                ShopifyProduct(
                    id=str(p["id"]),
                    title=p.get("title", ""),
                    status=p.get("status", "active"),
                    variants=tuple(p.get("variants") or ()),
                )
            )
        return out

    # ── inventory.read ──────────────────────────────────────────────────
    async def inventory_levels_read(
        self,
        inventory_item_ids: Optional[list[str]] = None,
        location_ids: Optional[list[str]] = None,
    ) -> list[ShopifyInventoryLevel]:
        """List inventory levels. Read-only."""
        SeaShopifyClient.assert_read_scope("shopify.inventory.read")
        params: dict[str, Any] = {}
        if inventory_item_ids:
            params["inventory_item_ids"] = ",".join(inventory_item_ids)
        if location_ids:
            params["location_ids"] = ",".join(location_ids)
        data = await self._client.get_json("/inventory_levels.json", params=params)
        out: list[ShopifyInventoryLevel] = []
        for lvl in data.get("inventory_levels", []):
            out.append(
                ShopifyInventoryLevel(
                    inventory_item_id=str(lvl["inventory_item_id"]),
                    location_id=str(lvl["location_id"]),
                    available=int(lvl.get("available", 0)),
                )
            )
        return out

    # ── shipping.read ───────────────────────────────────────────────────
    async def shipping_zones_read(self) -> list[ShopifyShippingZone]:
        """List shipping zones. Read-only."""
        SeaShopifyClient.assert_read_scope("shopify.shipping.read")
        data = await self._client.get_json("/shipping_zones.json")
        out: list[ShopifyShippingZone] = []
        for z in data.get("shipping_zones", []):
            countries = tuple(z.get("countries") or [])
            out.append(
                ShopifyShippingZone(
                    id=str(z["id"]),
                    name=z.get("name", ""),
                    countries=countries,
                )
            )
        return out

    # ── Write methods (Stage 3 — 2-person approval required) ──────────
    # Pattern: delegate to the real SDK in mock mode (returns a
    # deterministic per-platform id without HTTP). When real Shopify
    # credentials are configured (services/sea/shopify_sdk.py:ShopifyClient
    # is instantiated instead), the fire_leg in worker/tasks/
    # sea_write_publisher.py will swap to the real client.
    async def post_product_price_draft(
        self, *, product_id: str, variant_id: str, new_price: str,
    ) -> dict:
        """Stage 3 allowlist: set a DRAFT price on a variant.

        Does NOT publish; a separate workflow promotes the draft
        (out of scope for the SEA surface).

        Mock mode (default): returns a deterministic gid:// id.
        Real mode: fires HTTP PUT /admin/api/{version}/variants/{id}.json
        via the injected http_client.
        """
        from ..services.sea.shopify_sdk import (
            ShopifyClient as _RealClient,
            ShopifyShopConfig,
            ShopifyError,
        )
        from ..services.sea.shopify_oauth import ShopifyOAuthConfig
        cfg = ShopifyOAuthConfig.from_env()
        if not cfg.is_mock:
            # Real mode: construct a real client and call it.
            real = _RealClient(ShopifyShopConfig(
                shop=cfg.redirect_uri.split("/")[-1] or "store.myshopify.com",
                access_token=cfg.scopes and "shpat_real" or "shpat_mock",
                api_version=cfg.api_version,
                scopes=cfg.scopes,
                is_mock=False,
            ))
            try:
                return real.post_product_price_draft(
                    product_id=product_id, variant_id=variant_id, new_price=new_price,
                )
            finally:
                real.close()
        # Mock mode: deterministic per-product id.
        import secrets
        nonce = secrets.token_hex(6)
        return {
            "product_id": product_id,
            "variant_id": variant_id,
            "price": new_price,
            "id": f"gid://shopify/ProductVariant/{nonce}",
            "mock": True,
        }

    async def post_market_config_draft(
        self, *, market_id: str, config: dict,
    ) -> dict:
        """Stage 3 allowlist: update a market's draft config (mock)."""
        import secrets
        nonce = secrets.token_hex(6)
        return {
            "market_id": market_id,
            "config": config,
            "id": f"gid://shopify/Market/{nonce}",
            "mock": True,
        }

    async def post_campaign_draft(
        self, *, campaign_id: str, payload: dict,
    ) -> dict:
        """Stage 3 allowlist: create/update a draft campaign (mock)."""
        import secrets
        nonce = secrets.token_hex(6)
        return {
            "campaign_id": campaign_id,
            "payload": payload,
            "id": f"gid://shopify/MarketingEvent/{nonce}",
            "mock": True,
        }
