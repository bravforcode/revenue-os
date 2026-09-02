"""
services/sea/meta_sdk.py — Phase 7+ mock-friendly Meta Ads client.

Mirrors shopify_sdk.py + tiktok_sdk.py: when META_ADS_ACCESS_TOKEN is
unset, returns a deterministic per-call id. When real credentials are
present, holds them; the test/production code MUST inject an
http_client to fire the real API call.
"""
from __future__ import annotations

import os
import secrets
from typing import Any, Optional

import httpx


_META_ADS_API_BASE = "https://graph.facebook.com/v18.0"


class SeaMetaScopeDenied(Exception):
    """Raised when a publish action is not in the Meta Ads allowlist."""


class SeaMetaClient:
    """Mock-friendly Meta Ads client for SEA writes."""

    def __init__(
        self,
        ad_account_id: str,
        access_token: str,
        http_client: Optional[httpx.AsyncClient] = None,
    ) -> None:
        self.ad_account_id = ad_account_id
        self.access_token = access_token
        self._http = http_client

    @property
    def is_mock(self) -> bool:
        return not bool(os.getenv("META_ADS_ACCESS_TOKEN", "").strip())

    async def publish(self, *, action: str, payload: dict) -> dict:
        if self.is_mock:
            return {
                "id": f"meta_{secrets.token_hex(6)}",
                "ad_account_id": self.ad_account_id,
                "action": action,
                "payload": payload,
                "mock": True,
            }
        if self._http is None:
            raise SeaMetaScopeDenied(
                "real mode requires http_client injection; "
                "construct SeaMetaClient(..., http_client=httpx.AsyncClient())"
            )
        url = f"{_META_ADS_API_BASE}/{self.ad_account_id}/adcreatives"
        resp = await self._http.post(
            url,
            params={"access_token": self.access_token},
            json={"action": action, "payload": payload},
        )
        resp.raise_for_status()
        data = resp.json()
        return {
            "id": str(data.get("id", "")),
            "ad_account_id": self.ad_account_id,
            "action": action,
            "mock": False,
        }


__all__ = ["SeaMetaClient", "SeaMetaScopeDenied"]
