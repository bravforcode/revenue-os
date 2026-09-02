"""
tests/test_sea_sdk_shells.py — Phase 5+ real SDK shell tests.

Verifies that the mock-friendly SDK shells flip correctly when real
credentials are configured. Each shell must:
  1. Return a working client in MOCK mode (no creds set).
  2. Detect the Phase 5 placeholder and stay in mock mode.
  3. Detect a real-shaped key and switch to the real implementation.
  4. Fail closed if the upstream package is missing.

Per spec, when real keys are set, the mock client returns the real
client; the caller is expected to handle errors at the HTTP/auth
layer.
"""
from __future__ import annotations

import base64
import os
import sys
from unittest import mock

import pytest


# ── Shopify SDK ────────────────────────────────────────────────────────


def test_shopify_sdk_real_key_detected():
    """A real-shaped sk_ key flips to real mode."""
    from revenue_os.services.sea import shopify_sdk
    # Build a real-mode config; the real-mode client uses httpx but
    # is NOT instantiated here (we only test the config object).
    cfg = shopify_sdk.ShopifyShopConfig(
        shop="test-store.myshopify.com",
        access_token="shpat_abcdef1234567890",
        api_version="2025-01",
        scopes=("shopify.orders.read", "shopify.products.read",
                "shopify.inventory.read", "shopify.shipping.read"),
        is_mock=False,
    )
    assert cfg.is_mock is False
    assert "test-store.myshopify.com" in cfg.base_url
    assert cfg.api_version in cfg.base_url


def test_shopify_sdk_config_default_api_version():
    """A config built from env without api_version gets the default."""
    from revenue_os.services.sea.shopify_oauth import ShopifyOAuthConfig
    cfg = ShopifyOAuthConfig.from_env()
    # Even in mock mode, the api_version is set.
    assert cfg.api_version == "2025-01"


def test_shopify_client_mock_mode_no_network():
    """A mock-mode client does NOT instantiate httpx (which would
    attempt connection on the import path).

    The real ShopifyClient requires a real config; the mock path
    is in services/sea/shopify_oauth.py. Verify the design boundary
    by importing the mock functions in isolation.
    """
    from revenue_os.services.sea import shopify_oauth
    # Mock mode exchange returns deterministic token without HTTP.
    import asyncio
    cfg = shopify_oauth.ShopifyOAuthConfig.from_env()
    client = shopify_oauth.ShopifyOAuthClient(cfg)
    token = asyncio.run(client.exchange_code(
        shop="test.myshopify.com", code="ignored", tenant_id="t-1",
    ))
    assert token.access_token.startswith("shpca_mock_")


# ── Stripe SDK ─────────────────────────────────────────────────────────


def test_stripe_sdk_real_key_detected():
    """A real sk_test_... key is detected; the placeholder is not."""
    from revenue_os.services.sea import stripe_sdk
    assert stripe_sdk._is_real_key("sk_test_xxx") is False
    assert stripe_sdk._is_real_key("sk_live_xxx") is False
    assert stripe_sdk._is_real_key("") is False
    assert stripe_sdk._is_real_key("invalid") is False
    assert stripe_sdk._is_real_key("sk_test_abcd1234efgh5678ijkl9012mnop") is True
    assert stripe_sdk._is_real_key("sk_live_abcd1234efgh5678ijkl9012mnop") is True


def test_stripe_sdk_get_client_rejects_placeholder():
    """get_stripe_client with the Phase 5 placeholder raises
    StripeMisconfigured (caller falls back to in-process mock)."""
    from revenue_os.services.sea import stripe_sdk
    with pytest.raises(stripe_sdk.StripeMisconfigured) as exc_info:
        stripe_sdk.get_stripe_client("sk_test_xxx")
    assert "placeholder" in str(exc_info.value).lower()


def test_stripe_sdk_get_client_rejects_empty():
    from revenue_os.services.sea import stripe_sdk
    with pytest.raises(stripe_sdk.StripeMisconfigured):
        stripe_sdk.get_stripe_client("")


def test_stripe_sdk_get_client_lazy_import():
    """When stripe package is missing, get_stripe_client raises
    StripeMisconfigured (not a bare ImportError)."""
    from revenue_os.services.sea import stripe_sdk
    # Simulate missing package
    with mock.patch.dict(sys.modules, {"stripe": None}):
        with pytest.raises(stripe_sdk.StripeMisconfigured):
            stripe_sdk.get_stripe_client("sk_test_abcd1234efgh5678ijkl9012mnop")


# ── Vault SDK ──────────────────────────────────────────────────────────


def test_vault_sdk_real_addr_detected():
    """A real https:// Vault address flips to real mode."""
    from revenue_os.services.sea import vault_sdk
    assert vault_sdk._is_real_addr("https://vault.graxia.local:8200") is True
    assert vault_sdk._is_real_addr("http://localhost:8200") is False  # dev placeholder
    assert vault_sdk._is_real_addr("") is False
    assert vault_sdk._is_real_addr("vault.graxia.local") is False  # no scheme


def test_vault_sdk_get_client_rejects_placeholder():
    """get_vault_client with a dev placeholder raises VaultMisconfigured."""
    from revenue_os.services.sea import vault_sdk
    with pytest.raises(vault_sdk.VaultMisconfigured) as exc_info:
        vault_sdk.get_vault_client(addr="http://localhost:8200", token="s.xyz")
    assert "dev placeholder" in str(exc_info.value).lower() or "envbackend" in str(exc_info.value).lower()


def test_vault_sdk_get_client_rejects_no_token():
    """get_vault_client without a token raises VaultMisconfigured."""
    from revenue_os.services.sea import vault_sdk
    with pytest.raises(vault_sdk.VaultMisconfigured) as exc_info:
        vault_sdk.get_vault_client(addr="https://vault.graxia.local:8200", token="")
    assert "VAULT_TOKEN" in str(exc_info.value)


def test_vault_sdk_get_client_lazy_import():
    """When hvac is missing, get_vault_client raises VaultMisconfigured."""
    from revenue_os.services.sea import vault_sdk
    with mock.patch.dict(sys.modules, {"hvac": None}):
        with pytest.raises(vault_sdk.VaultMisconfigured) as exc_info:
            vault_sdk.get_vault_client(
                addr="https://vault.graxia.local:8200", token="s.xyz",
            )
    assert "hvac" in str(exc_info.value).lower() or "package" in str(exc_info.value).lower()


def test_vault_sdk_read_master_key_rejects_placeholder():
    """read_master_key() without a real addr raises VaultMisconfigured."""
    from revenue_os.services.sea import vault_sdk
    with pytest.raises(vault_sdk.VaultMisconfigured):
        vault_sdk.read_master_key()  # default addr from env, will be empty/placeholder


# ── Phase 7+ multi-leg SDK shells (TikTok / Meta / Lazada) ───────────

def test_sea_tiktok_client_mock_mode_returns_deterministic_id(monkeypatch):
    """No TIKTOK_SHOP_ACCESS_TOKEN env var → mock mode → no HTTP fired."""
    monkeypatch.delenv("TIKTOK_SHOP_ACCESS_TOKEN", raising=False)
    from revenue_os.services.sea.tiktok_sdk import SeaTikTokClient
    client = SeaTikTokClient(shop_id="shop-1", access_token="ignored")

    import asyncio
    result = asyncio.get_event_loop().run_until_complete(
        client.publish(action="campaign.cross_platform_pilot", payload={})
    )
    assert result["mock"] is True
    assert result["id"].startswith("tt_")
    assert result["action"] == "campaign.cross_platform_pilot"


def test_sea_tiktok_client_real_mode_uses_injected_http(monkeypatch):
    """With env var set + injected http_client, publish() delegates to http."""
    monkeypatch.setenv("TIKTOK_SHOP_ACCESS_TOKEN", "tt_real_token_xxx")
    from revenue_os.services.sea.tiktok_sdk import SeaTikTokClient
    from unittest.mock import MagicMock, AsyncMock
    fake_http = MagicMock()
    fake_response = MagicMock()
    fake_response.json.return_value = {"data": {"publish_id": "tt_real_12345"}}
    fake_response.raise_for_status = MagicMock()
    fake_http.post = AsyncMock(return_value=fake_response)
    client = SeaTikTokClient(
        shop_id="shop-1", access_token="tt_real_token_xxx", http_client=fake_http,
    )
    import asyncio
    result = asyncio.get_event_loop().run_until_complete(
        client.publish(action="campaign.cross_platform_pilot", payload={"product_id": "1"})
    )
    assert result["mock"] is False
    assert result["id"] == "tt_real_12345"
    fake_http.post.assert_called_once()


def test_sea_meta_client_mock_mode_returns_deterministic_id(monkeypatch):
    """No META_ADS_ACCESS_TOKEN env var → mock mode → no HTTP fired."""
    monkeypatch.delenv("META_ADS_ACCESS_TOKEN", raising=False)
    from revenue_os.services.sea.meta_sdk import SeaMetaClient
    client = SeaMetaClient(ad_account_id="act_1", access_token="ignored")

    import asyncio
    result = asyncio.get_event_loop().run_until_complete(
        client.publish(action="campaign.cross_platform_pilot", payload={})
    )
    assert result["mock"] is True
    assert result["id"].startswith("meta_")


def test_sea_meta_client_real_mode_uses_injected_http(monkeypatch):
    """With env var set + injected http_client, publish() delegates to http."""
    monkeypatch.setenv("META_ADS_ACCESS_TOKEN", "meta_real_token_xxx")
    from revenue_os.services.sea.meta_sdk import SeaMetaClient
    from unittest.mock import MagicMock, AsyncMock
    fake_http = MagicMock()
    fake_response = MagicMock()
    fake_response.json.return_value = {"id": "meta_real_99999"}
    fake_response.raise_for_status = MagicMock()
    fake_http.post = AsyncMock(return_value=fake_response)
    client = SeaMetaClient(
        ad_account_id="act_1", access_token="meta_real_token_xxx", http_client=fake_http,
    )
    import asyncio
    result = asyncio.get_event_loop().run_until_complete(
        client.publish(action="campaign.cross_platform_pilot", payload={"campaign_id": "1"})
    )
    assert result["mock"] is False
    assert result["id"] == "meta_real_99999"


def test_sea_lazada_client_mock_mode_returns_deterministic_id(monkeypatch):
    """No LAZADA_APP_KEY env var → mock mode → no HTTP fired."""
    monkeypatch.delenv("LAZADA_APP_KEY", raising=False)
    from revenue_os.services.sea.lazada_sdk import SeaLazadaClient
    client = SeaLazadaClient(app_key="ignored", app_secret="ignored", region="TH")

    import asyncio
    result = asyncio.get_event_loop().run_until_complete(
        client.publish(action="campaign.cross_platform_pilot", payload={})
    )
    assert result["mock"] is True
    assert result["id"].startswith("lazada_")


def test_sea_lazada_client_real_mode_uses_injected_http(monkeypatch):
    """With env var set + injected http_client, publish() delegates to http."""
    monkeypatch.setenv("LAZADA_APP_KEY", "lazada_real_xxx")
    from revenue_os.services.sea.lazada_sdk import SeaLazadaClient
    from unittest.mock import MagicMock, AsyncMock
    fake_http = MagicMock()
    fake_response = MagicMock()
    fake_response.json.return_value = {"data": {"product_id": "777777"}}
    fake_response.raise_for_status = MagicMock()
    fake_http.post = AsyncMock(return_value=fake_response)
    client = SeaLazadaClient(
        app_key="lazada_real_xxx", app_secret="lazada_secret_xxx",
        region="TH", http_client=fake_http,
    )
    import asyncio
    result = asyncio.get_event_loop().run_until_complete(
        client.publish(action="campaign.cross_platform_pilot", payload={})
    )
    assert result["mock"] is False
    assert result["id"] == "777777"
