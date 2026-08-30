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

    # ── Write methods intentionally omitted ────────────────────────────
    # push_fulfillment, create_order, update_product, etc. are NOT
    # implemented in this adapter. The legacy channels/shopify.py has
    # them, but per spec L266-269 the Phase 3 pilot is read-only. If a
    # caller needs to write, they must use the legacy adapter (under
    # spec L275-278 Stage 3 allowlist + 2-person approval).
    # Phase 4+ may add a SEPARATE write adapter behind a different
    # allowlist + StageGate.
