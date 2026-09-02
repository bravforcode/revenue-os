"""
services/sea/lazada_sdk.py — Phase 7+ mock-friendly Lazada Open Platform client.

Mirrors shopify_sdk.py + tiktok_sdk.py + meta_sdk.py: when LAZADA_APP_KEY
is unset, returns a deterministic per-call id. When real credentials
are present, holds them; the test/production code MUST inject an
http_client to fire the real API call.
"""
from __future__ import annotations

import os
import secrets
from typing import Any, Optional

import httpx


_LAZADA_API_BASE = "https://api.lazada.com/rest"


class SeaLazadaScopeDenied(Exception):
    """Raised when a publish action is not in the Lazada allowlist."""


class SeaLazadaClient:
    """Mock-friendly Lazada Open Platform client for SEA writes."""

    def __init__(
        self,
        app_key: str,
        app_secret: str,
        region: str = "TH",
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.app_key = app_key
        self.app_secret = app_secret
        self.region = region
        self._http = http_client

    @property
    def is_mock(self) -> bool:
        return not bool(os.getenv("LAZADA_APP_KEY", "").strip())

    async def publish(self, *, action: str, payload: dict) -> dict:
        if self.is_mock:
            return {
                "id": f"lazada_{secrets.token_hex(6)}",
                "region": self.region,
                "action": action,
                "payload": payload,
                "mock": True,
            }
        if self._http is None:
            raise SeaLazadaScopeDenied(
                "real mode requires http_client injection; "
                "construct SeaLazadaClient(..., http_client=httpx.AsyncClient())"
            )
        url = f"{_LAZADA_API_BASE}/product/create"
        resp = await self._http.post(
            url,
            params={"app_key": self.app_key},
            json={"action": action, "payload": payload},
        )
        resp.raise_for_status()
        data = resp.json()
        return {
            "id": str(data.get("data", {}).get("product_id", "")),
            "region": self.region,
            "action": action,
            "mock": False,
        }


__all__ = ["SeaLazadaClient", "SeaLazadaScopeDenied"]
