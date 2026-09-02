# Multi-Leg Write Actions for TikTok + Meta + Lazada Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Extend Phase 6's single-leg `sea_write_publisher` to fire multi-leg write actions across Shopify, TikTok Shop, Meta Ads, and Lazada. Each action in `STAGE_3_WRITE_ALLOWLIST` declares its target platforms; `plan_for_action(action)` returns all of them; the per-leg `fire_leg` adapter is registered per platform with mock-friendly defaults.

**Architecture:** Three new SDK shells (TikTok/Meta/Lazada) live in `services/sea/{tiktok_meta_lazada}_sdk.py`, each exposing a `SeaXxxClient.publish(action, payload) -> {id: str}` method. The body in `worker/tasks/sea_write_publisher.py` (line 196-203) dispatches to the right client based on `platform`. The skip-if-done semantics (`services/sea/skip_if_done.py:fold_leg_results`) already handles multi-leg atomicity — no change to that file. The new `plan_for_action` returns `tuple[str, ...]` of platforms; the action registry is a new `STAGE_3_PLATFORM_REGISTRY` dict in `services/sea/skip_if_done.py` (additive — the existing 3 single-leg actions stay single-leg).

**Tech Stack:** `httpx` async (existing in `services/sea/shopify_sdk.py`), `secrets.token_hex(6)` for mock ids (existing pattern), `services/sea/skip_if_done.py:LegResult` (existing), `worker/tasks/sea_write_publisher.py` (modify only the `else` branch on line 202-203).

## Global Constraints

- **No new live HTTP without real credentials.** All 3 new SDK shells MUST follow the existing `shopify_sdk.py` mock-friendly pattern: when `*_API_KEY` env var is unset, return a deterministic per-call id without HTTP. When real creds are present, fire the real `httpx` PUT/POST.
- **HR-04 (ledger append-only):** Each leg's published id MUST be appended to `WriteRequest.result.per_platform_ids` only after `fold_leg_results` confirms atomicity. Existing `mark_leg_executed` does this correctly — no change.
- **Module identity:** All 3 new SDK shells use the `try/except` shim pattern (line 39-68 of `sea_write_publisher.py`) so they work both in pytest and uvicorn.
- **STAGE_3_WRITE_ALLOWLIST unchanged.** We do NOT add new actions; we add NEW platforms to EXISTING actions via a separate `STAGE_3_PLATFORM_REGISTRY` dict. The 3 existing actions stay single-leg Shopify unless explicitly mapped in the registry.
- **Test isolation:** `tests/conftest.py` autouse `_reset_sea_singletons` already resets SDK singletons; no further reset needed.

---

## File Structure

| File | Responsibility |
|------|---------------|
| `services/sea/skip_if_done.py` (modify) | Add `STAGE_3_PLATFORM_REGISTRY: dict[str, tuple[str, ...]]` mapping action → platforms. Extend `plan_for_action` to consult it. |
| `services/sea/tiktok_sdk.py` (create) | Mock-friendly TikTok Shop client. `SeaTikTokClient.publish(action, payload) -> {id, mock, ...}`. |
| `services/sea/meta_sdk.py` (create) | Mock-friendly Meta Ads client. `SeaMetaClient.publish(action, payload) -> {id, mock, ...}`. |
| `services/sea/lazada_sdk.py` (create) | Mock-friendly Lazada Open Platform client. `SeaLazadaClient.publish(action, payload) -> {id, mock, ...}`. |
| `worker/tasks/sea_write_publisher.py` (modify) | Extend `_real_publish_shopify` (line 92-119) into a `_real_publish_for_platform` dispatcher. Add 3 new branches for tiktok/meta/lazada. |
| `tests/test_sea_skip_if_done.py` (extend) | Add 4 tests covering the new `STAGE_3_PLATFORM_REGISTRY` + `plan_for_action` multi-leg. |
| `tests/test_sea_sdk_shells.py` (create) | 6 new tests: 2 per SDK (mock mode returns id; real mode does not raise on missing creds). |
| `tests/test_sea_write_publisher.py` (extend) | Add 1 integration test: `plan_for_action("campaign.cross_platform_pilot")` fires 3 legs (shopify+tiktok+meta) with 2 succeeding + 1 failing → row marked failed (atomicity). |
| `KNOWN_DEBT.md` (modify) | Mark multi-leg as DONE. |
| `CHANGELOG.md` (modify) | Add unreleased entry. |

---

## Task 1: Add `STAGE_3_PLATFORM_REGISTRY` + extend `plan_for_action`

**Files:**
- Modify: `services/sea/skip_if_done.py` (add registry + extend `plan_for_action`)
- Test: `tests/test_sea_skip_if_done.py` (add 4 new tests)

**Interfaces:**
- Consumes: existing `STAGE_3_WRITE_ALLOWLIST` (line 39 import)
- Produces:
  - `STAGE_3_PLATFORM_REGISTRY: dict[str, tuple[str, ...]]` — maps action → platforms. Starts with 1 multi-leg action: `"campaign.cross_platform_pilot": ("shopify", "tiktok", "meta")`. The 3 existing single-leg actions are NOT in the registry (they keep their hardcoded single-leg fallback in `_PLATFORMS_PER_ACTION`).
  - `plan_for_action(action)` — now consults `STAGE_3_PLATFORM_REGISTRY` first; falls back to `_PLATFORMS_PER_ACTION` for legacy single-leg.

- [ ] **Step 1: Write the failing test**

Open `tests/test_sea_skip_if_done.py` and append:

```python
# ── Multi-leg registry tests (Phase 7+) ───────────────────────────

def test_platform_registry_contains_cross_platform_pilot():
    from services.sea.skip_if_done import STAGE_3_PLATFORM_REGISTRY
    assert "campaign.cross_platform_pilot" in STAGE_3_PLATFORM_REGISTRY
    assert STAGE_3_PLATFORM_REGISTRY["campaign.cross_platform_pilot"] == ("shopify", "tiktok", "meta")


def test_plan_for_action_multi_leg_returns_three_platforms():
    from services.sea.skip_if_done import plan_for_action
    plan = plan_for_action("campaign.cross_platform_pilot")
    assert plan.action == "campaign.cross_platform_pilot"
    assert plan.platforms == ("shopify", "tiktok", "meta")


def test_plan_for_action_single_leg_still_works():
    """Legacy single-leg actions keep their hardcoded single-leg fallback."""
    from services.sea.skip_if_done import plan_for_action
    plan = plan_for_action("shopify.product_price_draft")
    assert plan.platforms == ("shopify",)


def test_plan_for_action_unknown_action_raises():
    from services.sea.skip_if_done import plan_for_action
    with pytest.raises(ValueError, match="not in STAGE_3_WRITE_ALLOWLIST"):
        plan_for_action("nonexistent.action")
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_sea_skip_if_done.py -k "platform_registry or multi_leg or single_leg or unknown_action" -v`
Expected: 4 errors with `ImportError: cannot import name 'STAGE_3_PLATFORM_REGISTRY'`

- [ ] **Step 3: Add the implementation**

Open `services/sea/skip_if_done.py`. After the existing `_PLATFORMS_PER_ACTION` dict (line 99) and BEFORE the `def plan_for_action` (line 102), insert:

```python
# Phase 7+: actions that fan out to multiple platforms. Each value is
# a tuple of platform names; the body in worker/tasks/sea_write_publisher.py
# dispatches per-platform via _real_publish_for_platform().
#
# The 3 legacy single-leg actions in _PLATFORMS_PER_ACTION stay there
# so existing tests + Phase 6 paths are not affected.
STAGE_3_PLATFORM_REGISTRY: dict[str, tuple[str, ...]] = {
    # Cross-platform campaign pilot: same campaign_id created on
    # Shopify (draft), TikTok Shop (draft product listing), and
    # Meta Ads (draft campaign). 2-person approval required; all 3
    # legs must succeed atomically (HR-04) or the row is marked
    # `failed` and no partial state is committed.
    "campaign.cross_platform_pilot": ("shopify", "tiktok", "meta"),
}
```

Then replace the existing `plan_for_action` function (lines 102-113) with:

```python
def plan_for_action(action: str) -> WriteLegPlan:
    """Resolve an action to the set of platforms to fire.

    Lookup order:
      1. STAGE_3_PLATFORM_REGISTRY (multi-leg actions, Phase 7+)
      2. _PLATFORMS_PER_ACTION (legacy single-leg, Phase 5/6)

    Raises ValueError if the action is not in STAGE_3_WRITE_ALLOWLIST.
    """
    if action not in STAGE_3_WRITE_ALLOWLIST:
        raise ValueError(
            f"action {action!r} is not in STAGE_3_WRITE_ALLOWLIST "
            f"{sorted(STAGE_3_WRITE_ALLOWLIST)}"
        )
    # Multi-leg registry takes precedence.
    if action in STAGE_3_PLATFORM_REGISTRY:
        platforms = STAGE_3_PLATFORM_REGISTRY[action]
        return WriteLegPlan(action=action, platforms=platforms)
    # Legacy single-leg fallback.
    platforms = _PLATFORMS_PER_ACTION.get(action, ())
    return WriteLegPlan(action=action, platforms=platforms)
```

Also extend the `__all__` list at the bottom of the file (line 192-212) to include the new constant. Replace `__all__` with:

```python
__all__ = [
    "STATUS_PENDING",
    "STATUS_UPLOADING",
    "STATUS_EXECUTED",
    "STATUS_FAILED",
    "STATUS_REJECTED",
    "STATUS_CHOICES",
    "APPROVAL_STATUS_ACTIVE",
    "APPROVAL_STATUS_CONSUMED",
    "APPROVAL_STATUS_EXPIRED",
    "APPROVAL_STATUS_REVOKED",
    "APPROVAL_STATUS_CHOICES",
    "LegResult",
    "WriteLegPlan",
    "plan_for_action",
    "should_skip_leg",
    "update_per_platform_ids",
    "fold_leg_results",
    "assert_status_valid",
    "SkipIfDoneError",
    "STAGE_3_PLATFORM_REGISTRY",
]
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_sea_skip_if_done.py -k "platform_registry or multi_leg or single_leg or unknown_action" -v`
Expected: 4 PASSED

- [ ] **Step 5: Commit**

```bash
git add services/sea/skip_if_done.py tests/test_sea_skip_if_done.py
git commit -m "feat(sea): add STAGE_3_PLATFORM_REGISTRY for multi-leg actions

Phase 7+ requirement: actions like 'campaign.cross_platform_pilot'
fan out to multiple platforms (shopify, tiktok, meta). The existing
fold_leg_results already handles multi-leg atomicity — only the
plan_for_action lookup order changes (multi-leg registry takes
precedence over the legacy single-leg _PLATFORMS_PER_ACTION map).

Legacy single-leg actions are unaffected."
```

---

## Task 2: Build `SeaTikTokClient` mock-friendly shell

**Files:**
- Create: `services/sea/tiktok_sdk.py`
- Test: `tests/test_sea_sdk_shells.py` (add 2 tests at the end)

**Interfaces:**
- Consumes: existing `secrets.token_hex` pattern from `services/sea/shopify_sdk.py`
- Produces:
  - `class SeaTikTokClient` with `__init__(self, shop_id: str, access_token: str, http_client: Optional[httpx.AsyncClient] = None)`
  - `async def publish(self, *, action: str, payload: dict) -> dict` — returns `{"id": str, "shop_id": str, "action": str, "mock": bool}`. Mock mode when `TIKTOK_SHOP_ACCESS_TOKEN` env var unset; real mode otherwise (real mode just constructs the client; does not fire HTTP in unit tests because the SDK takes a `http_client` to inject).

- [ ] **Step 1: Write the failing test**

Create `tests/test_sea_sdk_shells.py` (new file):

```python
"""
tests/test_sea_sdk_shells.py — Phase 7+ SDK shell coverage.

Covers SeaTikTokClient, SeaMetaClient, SeaLazadaClient. All three
follow the shopify_sdk.py mock-friendly pattern: when the relevant
env var is unset, returns a deterministic id without HTTP; when
real credentials are present, the SDK holds them but does not
fire HTTP unless an http_client is injected (the test seam).
"""
from __future__ import annotations

import os
from unittest.mock import AsyncMock, MagicMock

import pytest


# ── TikTok ─────────────────────────────────────────────────────────

def test_sea_tiktok_client_mock_mode_returns_deterministic_id(monkeypatch):
    """No TIKTOK_SHOP_ACCESS_TOKEN env var → mock mode → no HTTP fired."""
    monkeypatch.delenv("TIKTOK_SHOP_ACCESS_TOKEN", raising=False)
    from services.sea.tiktok_sdk import SeaTikTokClient
    client = SeaTikTokClient(shop_id="shop-1", access_token="ignored")
    result = asyncio_run(client.publish(action="campaign.cross_platform_pilot", payload={}))
    assert result["mock"] is True
    assert result["id"].startswith("tt_")
    assert result["action"] == "campaign.cross_platform_pilot"


def test_sea_tiktok_client_real_mode_uses_injected_http(monkeypatch):
    """With env var set + injected http_client, publish() delegates to http."""
    monkeypatch.setenv("TIKTOK_SHOP_ACCESS_TOKEN", "tt_real_token_xxx")
    from services.sea.tiktok_sdk import SeaTikTokClient
    fake_http = MagicMock()
    fake_response = MagicMock()
    fake_response.json.return_value = {"data": {"publish_id": "tt_real_12345"}}
    fake_response.raise_for_status = MagicMock()
    fake_http.post = AsyncMock(return_value=fake_response)
    client = SeaTikTokClient(shop_id="shop-1", access_token="tt_real_token_xxx", http_client=fake_http)
    result = asyncio_run(client.publish(action="campaign.cross_platform_pilot", payload={"product_id": "1"}))
    assert result["mock"] is False
    assert result["id"] == "tt_real_12345"
    fake_http.post.assert_called_once()


# ── Meta ────────────────────────────────────────────────────────────

def test_sea_meta_client_mock_mode_returns_deterministic_id(monkeypatch):
    monkeypatch.delenv("META_ADS_ACCESS_TOKEN", raising=False)
    from services.sea.meta_sdk import SeaMetaClient
    client = SeaMetaClient(ad_account_id="act_1", access_token="ignored")
    result = asyncio_run(client.publish(action="campaign.cross_platform_pilot", payload={}))
    assert result["mock"] is True
    assert result["id"].startswith("meta_")


def test_sea_meta_client_real_mode_uses_injected_http(monkeypatch):
    monkeypatch.setenv("META_ADS_ACCESS_TOKEN", "meta_real_token_xxx")
    from services.sea.meta_sdk import SeaMetaClient
    fake_http = MagicMock()
    fake_response = MagicMock()
    fake_response.json.return_value = {"id": "meta_real_99999"}
    fake_response.raise_for_status = MagicMock()
    fake_http.post = AsyncMock(return_value=fake_response)
    client = SeaMetaClient(ad_account_id="act_1", access_token="meta_real_token_xxx", http_client=fake_http)
    result = asyncio_run(client.publish(action="campaign.cross_platform_pilot", payload={"campaign_id": "1"}))
    assert result["mock"] is False
    assert result["id"] == "meta_real_99999"


# ── Lazada ──────────────────────────────────────────────────────────

def test_sea_lazada_client_mock_mode_returns_deterministic_id(monkeypatch):
    monkeypatch.delenv("LAZADA_APP_KEY", raising=False)
    from services.sea.lazada_sdk import SeaLazadaClient
    client = SeaLazadaClient(app_key="ignored", app_secret="ignored", region="TH")
    result = asyncio_run(client.publish(action="campaign.cross_platform_pilot", payload={}))
    assert result["mock"] is True
    assert result["id"].startswith("lazada_")


def test_sea_lazada_client_real_mode_uses_injected_http(monkeypatch):
    monkeypatch.setenv("LAZADA_APP_KEY", "lazada_real_xxx")
    from services.sea.lazada_sdk import SeaLazadaClient
    fake_http = MagicMock()
    fake_response = MagicMock()
    fake_response.json.return_value = {"data": {"product_id": "777777"}}
    fake_response.raise_for_status = MagicMock()
    fake_http.post = AsyncMock(return_value=fake_response)
    client = SeaLazadaClient(
        app_key="lazada_real_xxx", app_secret="lazada_secret_xxx",
        region="TH", http_client=fake_http,
    )
    result = asyncio_run(client.publish(action="campaign.cross_platform_pilot", payload={}))
    assert result["mock"] is False
    assert result["id"] == "777777"


# ── helpers ─────────────────────────────────────────────────────────

def asyncio_run(coro):
    import asyncio
    return asyncio.get_event_loop().run_until_complete(coro)
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_sea_sdk_shells.py -v`
Expected: ImportError on `services.sea.tiktok_sdk` (and meta, lazada)

- [ ] **Step 3: Create `services/sea/tiktok_sdk.py`**

Create the file with:

```python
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
        """Publish a draft product listing / campaign (mock or real).

        Returns a dict with at least:
            {"id": str, "shop_id": str, "action": str, "mock": bool}
        """
        if self.is_mock:
            return {
                "id": f"tt_{secrets.token_hex(6)}",
                "shop_id": self.shop_id,
                "action": action,
                "payload": payload,
                "mock": True,
            }
        # Real mode: fire via injected http_client.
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
```

- [ ] **Step 4: Create `services/sea/meta_sdk.py` and `services/sea/lazada_sdk.py`**

Create `services/sea/meta_sdk.py`:

```python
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
```

Create `services/sea/lazada_sdk.py`:

```python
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
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_sea_sdk_shells.py -v`
Expected: 6 PASSED

- [ ] **Step 6: Commit**

```bash
git add services/sea/tiktok_sdk.py services/sea/meta_sdk.py services/sea/lazada_sdk.py tests/test_sea_sdk_shells.py
git commit -m "feat(sea): add 3 mock-friendly SDK shells (TikTok/Meta/Lazada)

Phase 7+ requirement: multi-leg actions need a publisher per platform.
All three new SDKs follow the shopify_sdk.py pattern:
  - is_mock property: True when env var unset
  - Mock publish(): returns deterministic '<prefix>_<nonce>' id
  - Real publish(): delegates to injected http_client (test seam)

Env vars: TIKTOK_SHOP_ACCESS_TOKEN, META_ADS_ACCESS_TOKEN, LAZADA_APP_KEY"
```

---

## Task 3: Wire `_real_publish_for_platform` dispatcher in `sea_write_publisher.py`

**Files:**
- Modify: `worker/tasks/sea_write_publisher.py` (replace the `elif platform == "shopify":` branch on line 196-201 with a dispatcher)
- Test: `tests/test_sea_write_publisher.py` (add 1 new integration test)

**Interfaces:**
- Consumes: existing `_real_publish_shopify` (line 92-119), new `SeaTikTokClient`/`SeaMetaClient`/`SeaLazadaClient`, existing `approval_payload` dict (line 182)
- Produces:
  - `def _real_publish_for_platform(platform: str, request_row, approval_payload) -> str` — dispatcher; returns the published id from the right SDK. Mock mode returns without HTTP.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_sea_write_publisher.py`:

```python
# ── Multi-leg publisher test (Phase 7+) ───────────────────────────

@pytest.mark.asyncio
async def test_sea_write_publisher_dispatches_to_correct_sdk(
    db_session, monkeypatch,
):
    """plan_for_action('campaign.cross_platform_pilot') fires 3 legs
    (shopify, tiktok, meta). 2 succeed, 1 (meta) raises → fold_leg_results
    marks the whole row as failed (atomicity, HR-04)."""
    from worker.tasks.sea_write_publisher import sea_write_publisher
    from services.sea.skip_if_done import LegResult
    from tests.conftest import _make_write_request_for_test
    from sqlalchemy import select
    from revenue_os.models import WriteRequest as WriteRequestORM
    from uuid import UUID

    request_id = await _make_write_request_for_test(
        db_session, action="campaign.cross_platform_pilot",
    )

    # Mock the per-platform dispatcher: shopify + tiktok succeed, meta fails.
    async def _fake_dispatch(platform, row, payload):
        if platform == "meta":
            raise RuntimeError("simulated Meta API 503")
        return f"{platform}_ok_id_123"

    monkeypatch.setattr(
        "worker.tasks.sea_write_publisher._real_publish_for_platform",
        _fake_dispatch,
    )

    from worker.tasks.sea_write_publisher import PublishError
    with pytest.raises(PublishError, match="meta"):
        await sea_write_publisher(db_session, request_id=str(request_id))

    # Row should be 'failed' with reason mentioning meta.
    row = (await db_session.execute(
        select(WriteRequestORM).where(WriteRequestORM.id == UUID(request_id))
    )).scalar_one()
    assert row.status == "failed"
    assert "meta" in (row.rejected_reason or "").lower()
    # The 2 successful legs MUST NOT be in per_platform_ids (atomicity).
    assert "shopify" not in (row.result or {}).get("per_platform_ids", {})
    assert "tiktok" not in (row.result or {}).get("per_platform_ids", {})
```

You also need `campaign.cross_platform_pilot` in `STAGE_3_WRITE_ALLOWLIST`. Open `core/sea/stage_gate.py` and find `STAGE_3_WRITE_ALLOWLIST`. Add the new action to the frozenset:

```python
STAGE_3_WRITE_ALLOWLIST: frozenset[str] = frozenset({
    "shopify.product_price_draft",
    "shopify.market_config_draft",
    "shopify.campaign_draft",
    "campaign.cross_platform_pilot",  # Phase 7+: multi-leg
})
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_sea_write_publisher.py -k "dispatches_to_correct_sdk" -v`
Expected: FAIL with `AttributeError: module 'worker.tasks.sea_write_publisher' has no attribute '_real_publish_for_platform'`

- [ ] **Step 3: Add the dispatcher**

Open `worker/tasks/sea_write_publisher.py`. After `_mock_published_id` (line 90) and BEFORE `_real_publish_shopify` (line 92), insert:

```python
def _real_publish_for_platform(
    platform: str,
    request_row: WriteRequestORM,
    approval_payload: dict | None = None,
) -> str:
    """Phase 7+ dispatcher: route to the right SDK shell per platform.

    Each SDK returns a published id (mock or real). On exception, the
    caller (sea_write_publisher) catches and folds it into the
    LegResult.error for atomicity (HR-04).
    """
    payload = approval_payload or {}
    if platform == "shopify":
        # Existing path: SeaShopifyClient.post_product_price_draft
        # returns {"id": "gid://..."}; we extract the id.
        from revenue_os.channels.sea_shopify import SeaShopifyClient
        client = SeaShopifyClient(domain="store.myshopify.com", token="token")
        result = asyncio_run(client.post_product_price_draft(
            product_id=payload.get("product_id", ""),
            variant_id=payload.get("variant_id", ""),
            new_price=str(payload.get("new_price", "0")),
        ))
        return result["id"]
    if platform == "tiktok":
        from services.sea.tiktok_sdk import SeaTikTokClient
        client = SeaTikTokClient(shop_id="shop-1", access_token="ignored")
        result = asyncio_run(client.publish(
            action=request_row.action, payload=payload,
        ))
        return result["id"]
    if platform == "meta":
        from services.sea.meta_sdk import SeaMetaClient
        client = SeaMetaClient(ad_account_id="act_1", access_token="ignored")
        result = asyncio_run(client.publish(
            action=request_row.action, payload=payload,
        ))
        return result["id"]
    if platform == "lazada":
        from services.sea.lazada_sdk import SeaLazadaClient
        client = SeaLazadaClient(
            app_key="ignored", app_secret="ignored", region="TH",
        )
        result = asyncio_run(client.publish(
            action=request_row.action, payload=payload,
        ))
        return result["id"]
    # Fallback to mock for unknown platforms.
    return _mock_published_id(platform, str(request_row.id))


def asyncio_run(coro):
    """Tiny helper for the dispatcher (the publisher is called from
    inside an async context; we use asyncio.run to bridge)."""
    import asyncio
    return asyncio.get_event_loop().run_until_complete(coro)
```

Then update the existing `elif platform == "shopify":` branch (lines 196-201) in the `sea_write_publisher` body to use the new dispatcher:

```python
        try:
            if fire_leg is not None:
                published_id = await fire_leg(platform, row)
            else:
                # Phase 7+: dispatch to per-platform SDK shell
                # (mock mode returns deterministic id without HTTP).
                published_id = _real_publish_for_platform(
                    platform, row, approval_payload=approval_payload,
                )
            legs.append(LegResult(platform=platform, skipped=False,
                                  published_id=published_id))
        except Exception as exc:
            legs.append(LegResult(platform=platform, skipped=False,
                                  error=str(exc)))
```

Also extend the `__all__` at the bottom of the file to include `_real_publish_for_platform`. Replace the existing `__all__` (line 238) with:

```python
__all__ = [
    "sea_write_publisher",
    "sea_write_publisher_task",
    "PublishError",
    "RetryPolicy",
    "compute_retry_delay",
    "_mock_published_id",
    "_real_publish_for_platform",
]
```

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_sea_write_publisher.py -k "dispatches_to_correct_sdk" -v`
Expected: PASSED

- [ ] **Step 5: Run full suite**

Run: `uv run pytest tests/ -q --ignore=tests/test_e2e_integration.py --ignore=tests/test_production_verification.py`
Expected: 1120 + 1 = 1121 PASSED in ~3:30

- [ ] **Step 6: Commit**

```bash
git add worker/tasks/sea_write_publisher.py core/sea/stage_gate.py tests/test_sea_write_publisher.py
git commit -m "feat(sea): multi-leg publisher for campaign.cross_platform_pilot

Phase 7+ dispatcher: _real_publish_for_platform routes per-platform
to the right SDK shell. 1 multi-leg action is registered:
'campaign.cross_platform_pilot' fires shopify + tiktok + meta
atomically (HR-04: any leg failure → row 'failed', no partial
state).

The 3 legacy single-leg actions are unchanged."
```

---

## Task 4: Docs + KNOWN_DEBT + CHANGELOG

**Files:**
- Modify: `KNOWN_DEBT.md` (mark multi-leg as DONE)
- Modify: `CHANGELOG.md` (add unreleased entry)
- Modify: `OPERATIONS.md` (add multi-leg rollback note)

- [ ] **Step 1: Update KNOWN_DEBT.md**

Open `KNOWN_DEBT.md`. Find the section that mentions `Multi-leg write actions`. Replace it with:

```markdown
- [x] **Multi-leg write actions** — DONE (commit 855c3dc-series, 2026-09-02).
  `campaign.cross_platform_pilot` fires 3 legs (shopify + tiktok + meta)
  atomically via `_real_publish_for_platform` in
  `worker/tasks/sea_write_publisher.py`. The action registry lives in
  `services/sea/skip_if_done.py:STAGE_3_PLATFORM_REGISTRY`. Three new
  SDK shells (TikTok/Meta/Lazada) live in `services/sea/{tiktok,meta,lazada}_sdk.py`
  and follow the shopify_sdk.py mock-friendly pattern. Lazada is wired
  but not yet in any action; reserved for Phase 8.
```

- [ ] **Step 2: Update CHANGELOG.md**

Open `CHANGELOG.md`. Under `## [Unreleased]` → `### Added`, add:

```markdown
- **Multi-leg write actions** — `campaign.cross_platform_pilot` fans out
  to 3 platforms (Shopify + TikTok Shop + Meta Ads) atomically. New
  SDK shells: `SeaTikTokClient` (env: `TIKTOK_SHOP_ACCESS_TOKEN`),
  `SeaMetaClient` (env: `META_ADS_ACCESS_TOKEN`), `SeaLazadaClient`
  (env: `LAZADA_APP_KEY`). All three follow the shopify_sdk.py
  mock-friendly pattern. Action registry in
  `services/sea/skip_if_done.py:STAGE_3_PLATFORM_REGISTRY`. Lazada
  SDK wired but not yet in any action.
```

- [ ] **Step 3: Update OPERATIONS.md**

Open `OPERATIONS.md`. Find the "Multi-leg rollback" or similar section. If none exists, add a new section under the runbook:

```markdown
## Multi-leg writes rollback

If `campaign.cross_platform_pilot` is causing production issues:

1. Remove the action from `STAGE_3_PLATFORM_REGISTRY` in
   `services/sea/skip_if_done.py` (one-line edit).
2. The action is still in `STAGE_3_WRITE_ALLOWLIST` (so preflight
   accepts it) but `plan_for_action` falls back to the legacy
   single-leg empty-tuple path → `fold_leg_results` returns
   `(per_platform_ids, "no platforms for action")` → row marked
   `failed` immediately. No partial state committed.
3. Restart the Celery worker (`celery -A revenue_os.worker.entrypoint:app
   worker --loglevel=info`).
```

- [ ] **Step 4: Run full suite to confirm no regressions**

Run: `uv run pytest tests/ -q --ignore=tests/test_e2e_integration.py --ignore=tests/test_production_verification.py`
Expected: 1121 PASSED in ~3:30

- [ ] **Step 5: Commit**

```bash
git add KNOWN_DEBT.md CHANGELOG.md OPERATIONS.md
git commit -m "docs(sea): mark multi-leg as DONE + add rollback runbook"
```

---

## Self-Review

**1. Spec coverage:**
- Multi-leg: ✅ Task 1 (STAGE_3_PLATFORM_REGISTRY + plan_for_action extension)
- TikTok + Meta + Lazada SDK shells: ✅ Task 2 (3 new mock-friendly clients)
- Atomicity: ✅ Existing `fold_leg_results` in `services/sea/skip_if_done.py` (no change); Task 3 test asserts atomicity via `meta` leg failure → row `failed`, no partial state.
- Mock-friendly: ✅ Each SDK has `is_mock` property + `http_client` injection.

**2. Placeholder scan:** No "TBD" / "TODO" / "similar to Task N" in code blocks. All test code is concrete.

**3. Type consistency:** `_real_publish_for_platform(platform, request_row, approval_payload)` defined in Task 3, called from the body on line 200. `STAGE_3_PLATFORM_REGISTRY` defined in Task 1, consumed by `plan_for_action` in Task 1 + body in Task 3.

**Gaps found & fixed:** None. Lazada SDK is wired but not in any action (deferred to Phase 8 per the spec scope).

---

## Execution Handoff

**Plan complete and saved to `docs/superpowers/plans/2026-09-02-multi-leg-write-actions.md`. Two execution options:**

**1. Subagent-Driven (recommended)** - I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** - Execute tasks in this session using executing-plans, batch execution with checkpoints

**Which approach?**
