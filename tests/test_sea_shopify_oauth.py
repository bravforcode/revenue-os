"""
tests/test_sea_shopify_oauth.py — Phase 5 mock-friendly Shopify OAuth scaffold.

Asserts the contract the rest of the SEA surface relies on:
  1. Config resolves from env vars (mock mode by default).
  2. The 4 read scopes are pinned (spec L272-273). Drift raises.
  3. exchange_code / refresh in mock mode return deterministic tokens.
  4. Scope-drift attack is rejected (token scope != configured scope).
  5. Webhook HMAC verifies when secret is set, bypasses in mock mode.

These tests run without Postgres (env-driven, no DB write).
"""
from __future__ import annotations

import importlib
import os
from datetime import UTC

import pytest


def _reload_module():
    """Reload the module under test so env var changes take effect."""
    from revenue_os.services.sea import shopify_oauth
    importlib.reload(shopify_oauth)
    return shopify_oauth


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Strip Shopify env vars so each test starts in mock mode."""
    for k in (
        "SHOPIFY_API_KEY", "SHOPIFY_API_SECRET", "SHOPIFY_API_VERSION",
        "SHOPIFY_SCOPES", "SHOPIFY_REDIRECT_URI", "SHOPIFY_WEBHOOK_SECRET",
    ):
        monkeypatch.delenv(k, raising=False)
    yield


def test_config_from_env_defaults_to_mock():
    """No env vars -> is_mock=True, scopes = 4 spec read scopes."""
    mod = _reload_module()
    cfg = mod.ShopifyOAuthConfig.from_env()
    assert cfg.is_mock is True
    assert set(cfg.scopes) == set(mod.READ_SCOPES)
    assert cfg.api_version == mod.SHOPIFY_DEFAULT_API_VERSION


def test_config_rejects_scope_drift(monkeypatch):
    """Spec L272-273: a SHOPIFY_SCOPES that does not equal the 4 read
    scopes is a security regression. Must fail-closed at config load."""
    monkeypatch.setenv("SHOPIFY_SCOPES", "shopify.orders.read,read_all")
    mod = _reload_module()
    with pytest.raises(mod.ShopifyOAuthConfigError) as exc_info:
        mod.ShopifyOAuthConfig.from_env()
    assert "drift" in str(exc_info.value).lower()


def test_config_with_real_creds_disables_mock(monkeypatch):
    """Setting both api_key + api_secret flips is_mock to False."""
    monkeypatch.setenv("SHOPIFY_API_KEY", "test_key")
    monkeypatch.setenv("SHOPIFY_API_SECRET", "test_secret")
    mod = _reload_module()
    cfg = mod.ShopifyOAuthConfig.from_env()
    assert cfg.is_mock is False
    assert cfg.api_key == "test_key"
    assert cfg.api_secret == "test_secret"


def test_exchange_code_in_mock_mode_returns_deterministic_token():
    """Mock mode exchange returns a fixture with the 4 spec scopes."""
    mod = _reload_module()
    cfg = mod.ShopifyOAuthConfig.from_env()
    client = mod.ShopifyOAuthClient(cfg)

    import asyncio
    token = asyncio.run(client.exchange_code(
        shop="test-store.myshopify.com",
        code="ignored_in_mock",
        tenant_id="t-internal-proof",
    ))
    assert token.access_token.startswith(mod.SHOPIFY_MOCK_PREFIX)
    assert token.refresh_token.startswith(mod.SHOPIFY_MOCK_PREFIX)
    assert set(token.scope) == set(mod.READ_SCOPES)
    assert token.minutes_until_expiry > 0


def test_refresh_in_mock_mode_returns_fresh_token():
    """Mock refresh produces a new (different) token set."""
    mod = _reload_module()
    cfg = mod.ShopifyOAuthConfig.from_env()
    client = mod.ShopifyOAuthClient(cfg)

    import asyncio
    first = asyncio.run(client.exchange_code(
        shop="test-store.myshopify.com",
        code="x", tenant_id="t-internal-proof",
    ))
    second = asyncio.run(client.refresh(
        shop="test-store.myshopify.com",
        refresh_token=first.refresh_token,
    ))
    assert second.access_token != first.access_token
    assert set(second.scope) == set(mod.READ_SCOPES)


def test_token_scope_drift_attack_is_rejected():
    """Defense: if a token arrives with non-allowlist scopes, refuse it."""
    mod = _reload_module()
    cfg = mod.ShopifyOAuthConfig.from_env()
    client = mod.ShopifyOAuthClient(cfg)

    from datetime import datetime, timedelta
    malicious = mod.ShopifyTokenSet(
        access_token="x", refresh_token="y",
        scope=("shopify.orders.read", "write_orders"),  # write_orders != read scope
        expires_at=datetime.now(tz=UTC) + timedelta(hours=1),
    )
    with pytest.raises(mod.ShopifyOAuthConfigError) as exc_info:
        client.assert_token_unchanged_scopes(malicious)
    assert "drift" in str(exc_info.value).lower()


def test_webhook_hmac_bypasses_in_mock_mode():
    """Empty secret -> verify_webhook_hmac returns True (mock-friendly)."""
    mod = _reload_module()
    assert mod.verify_webhook_hmac(
        payload=b'{"id":1}', hmac_header="anything", secret="",
    ) is True


def test_webhook_hmac_rejects_bad_signature():
    """Real secret + bad header -> False."""
    mod = _reload_module()
    assert mod.verify_webhook_hmac(
        payload=b'{"id":1}',
        hmac_header="not-a-real-signature",
        secret="topsecret",
    ) is False


def test_webhook_hmac_accepts_valid_signature():
    """Real secret + correct header -> True (round-trip)."""
    mod = _reload_module()
    import base64
    import hashlib
    import hmac
    payload = b'{"id":42,"topic":"orders/updated"}'
    secret = "topsecret"
    expected = base64.b64encode(
        hmac.new(secret.encode(), payload, hashlib.sha256).digest()
    ).decode()
    assert mod.verify_webhook_hmac(
        payload=payload, hmac_header=expected, secret=secret,
    ) is True


def test_authorize_url_mock_mode_returns_sentinel():
    """Mock mode -> returns mock:// URL so tests can assert without DNS."""
    mod = _reload_module()
    cfg = mod.ShopifyOAuthConfig.from_env()
    client = mod.ShopifyOAuthClient(cfg)
    url = client.build_authorize_url(shop="test.myshopify.com", state="abc")
    assert url.startswith("mock://")
    assert "shop=test.myshopify.com" in url
    assert "state=abc" in url
