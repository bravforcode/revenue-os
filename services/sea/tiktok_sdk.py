"""
services/sea/tiktok_sdk.py — Phase 7+ mock-friendly TikTok Shop client.

Mirrors the shopify_sdk.py pattern: when TIKTOK_SHOP_ACCESS_TOKEN is
unset, returns a deterministic per-call id without HTTP. When real
credentials are present, the SDK holds them but only fires HTTP
through the injected http_client (test seam). Production wiring
adds the real httpx.AsyncClient + the official TikTok Shop Open
API endpoint URL.
"""
from __future__ import annotations

import os
import secrets
from typing import Any, Optional

import httpx


# Real API base (Phase 7+). Mock mode never reaches it.
_TIKTOK_SHOP_API_BASE = "https://open-api.tiktokglobalshop.com"


class SeaTikTokScopeDenied(Exception):
    """Raised when a publish action is not in the TikTok Shop allowlist."""


class SeaTikTokClient:
    """Mock-friendly TikTok Shop client for SEA writes.

    Usage:
        client = SeaTikTokClient(shop_id=..., access_token=...)
        result = await client.publish(action="...", payload={...})

    Mock mode (default): returns a deterministic `tt_<nonce>` id.
    Real mode (TIKTOK_SHOP_ACCESS_TOKEN env var set): holds the
    token; the test/production code MUST inject an http_client
    to fire the real API call.
    """

    def __init__(
        self,
        shop_id: str,
        access_token: str,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.shop_id = shop_id
        self.access_token = access_token
        self._http = http_client

    @property
    def is_mock(self) -> bool:
        return not bool(os.getenv("TIKTOK_SHOP_ACCESS_TOKEN", "").strip())

    async def publish(self, *, action: str, payload: dict) -> dict:
        """Publish a draft product listing / campaign (mock or real)."""
        if self.is_mock:
            return {
                "id": f"tt_{secrets.token_hex(6)}",
                "shop_id": self.shop_id,
                "action": action,
                "payload": payload,
                "mock": True,
            }
        if self._http is None:
            raise SeaTikTokScopeDenied(
                "real mode requires http_client injection; "
                "construct SeaTikTokClient(..., http_client=httpx.AsyncClient())"
            )
        url = f"{_TIKTOK_SHOP_API_BASE}/product/create"
        resp = await self._http.post(
            url,
            headers={"x-tts-access-token": self.access_token},
            json={"action": action, "payload": payload},
        )
        resp.raise_for_status()
        data = resp.json()
        return {
            "id": str(data.get("data", {}).get("publish_id", "")),
            "shop_id": self.shop_id,
            "action": action,
            "mock": False,
        }


__all__ = ["SeaTikTokClient", "SeaTikTokScopeDenied"]
