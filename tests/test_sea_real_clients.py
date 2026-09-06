"""No-DB tests for services/sea/real_clients.py.

Covers the mock/real detection logic for each of the 5 external
integrations (Shopify, Stripe, Vault, Anthropic, Resend) plus the
unified accessor surface (safe_get_*). All tests use monkeypatch to
control the env; no DB or network.
"""
from __future__ import annotations

import pytest

from revenue_os.services.sea.real_clients import (
    PREDICATES,
    is_real_mode,
    safe_get_shopify_client,
    safe_get_stripe_client,
    safe_get_vault_client,
    summarize_real_mode,
)

# ── Per-integration predicates ───────────────────────────────────────


class TestIsStripeReal:
    def test_stripe_mock_when_unset(self, monkeypatch):
        monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
        assert is_real_mode("stripe") is False

    def test_stripe_mock_when_placeholder(self, monkeypatch):
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_xxx")
        assert is_real_mode("stripe") is False

    def test_stripe_real_when_sk_test(self, monkeypatch):
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_abc123def456ghi789")
        assert is_real_mode("stripe") is True

    def test_stripe_real_when_sk_live(self, monkeypatch):
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_abc123def456ghi789")
        assert is_real_mode("stripe") is True

    def test_stripe_mock_when_unrecognized_format(self, monkeypatch):
        monkeypatch.setenv("STRIPE_SECRET_KEY", "not-a-stripe-key")
        assert is_real_mode("stripe") is False


class TestIsVaultReal:
    def test_vault_mock_when_unset(self, monkeypatch):
        monkeypatch.delenv("VAULT_ADDR", raising=False)
        monkeypatch.delenv("VAULT_TOKEN", raising=False)
        assert is_real_mode("vault") is False

    def test_vault_mock_when_localhost_placeholder(self, monkeypatch):
        monkeypatch.setenv("VAULT_ADDR", "http://localhost:8200")
        monkeypatch.setenv("VAULT_TOKEN", "hvs.xxx")
        assert is_real_mode("vault") is False

    def test_vault_mock_when_addr_real_but_token_missing(self, monkeypatch):
        monkeypatch.setenv("VAULT_ADDR", "https://vault.graxia.ai")
        monkeypatch.delenv("VAULT_TOKEN", raising=False)
        assert is_real_mode("vault") is False

    def test_vault_real_when_https_and_token(self, monkeypatch):
        monkeypatch.setenv("VAULT_ADDR", "https://vault.graxia.ai")
        monkeypatch.setenv("VAULT_TOKEN", "hvs.real_token_xyz")
        assert is_real_mode("vault") is True


class TestIsShopifyReal:
    def test_shopify_mock_when_both_unset(self, monkeypatch):
        monkeypatch.delenv("SHOPIFY_API_KEY", raising=False)
        monkeypatch.delenv("SHOPIFY_API_SECRET", raising=False)
        assert is_real_mode("shopify") is False

    def test_shopify_mock_when_only_key_set(self, monkeypatch):
        monkeypatch.setenv("SHOPIFY_API_KEY", "real_key")
        monkeypatch.delenv("SHOPIFY_API_SECRET", raising=False)
        assert is_real_mode("shopify") is False

    def test_shopify_mock_when_only_secret_set(self, monkeypatch):
        monkeypatch.delenv("SHOPIFY_API_KEY", raising=False)
        monkeypatch.setenv("SHOPIFY_API_SECRET", "real_secret")
        assert is_real_mode("shopify") is False

    def test_shopify_real_when_both_set(self, monkeypatch):
        monkeypatch.setenv("SHOPIFY_API_KEY", "real_key")
        monkeypatch.setenv("SHOPIFY_API_SECRET", "real_secret")
        assert is_real_mode("shopify") is True

    def test_shopify_mock_when_empty_strings(self, monkeypatch):
        # Empty strings are falsy via .strip() so both-empty means mock
        monkeypatch.setenv("SHOPIFY_API_KEY", "  ")
        monkeypatch.setenv("SHOPIFY_API_SECRET", "")
        assert is_real_mode("shopify") is False


class TestIsAnthropicReal:
    def test_anthropic_mock_when_unset(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        assert is_real_mode("anthropic") is False

    def test_anthropic_mock_when_wrong_prefix(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-wrong-prefix-xxxxx")
        assert is_real_mode("anthropic") is False

    def test_anthropic_real_when_sk_ant(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-api03-abcdefghijk")
        assert is_real_mode("anthropic") is True

    def test_anthropic_mock_when_too_short(self, monkeypatch):
        # Even with correct prefix, too-short key is mock
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-x")
        assert is_real_mode("anthropic") is False


class TestIsResendReal:
    def test_resend_mock_when_unset(self, monkeypatch):
        monkeypatch.delenv("RESEND_API_KEY", raising=False)
        assert is_real_mode("resend") is False

    def test_resend_real_when_re_prefix(self, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "re_abcdef1234567890")
        assert is_real_mode("resend") is True

    def test_resend_mock_when_wrong_prefix(self, monkeypatch):
        monkeypatch.setenv("RESEND_API_KEY", "sk-not-resend-xxxx")
        assert is_real_mode("resend") is False


class TestIsRealModeEdgeCases:
    def test_unknown_integration_defaults_to_mock(self):
        """Unknown integration names must default to mock (safe side:
        never accidentally call a real API)."""
        assert is_real_mode("nonexistent") is False
        assert is_real_mode("") is False

    def test_predicate_registry_covers_all_5_integrations(self):
        assert set(PREDICATES.keys()) == {
            "shopify", "stripe", "vault", "anthropic", "resend",
        }


# ── summarize_real_mode ───────────────────────────────────────────────


class TestSummarizeRealMode:
    def test_all_mock_in_clean_env(self, monkeypatch):
        for k in (
            "STRIPE_SECRET_KEY", "VAULT_ADDR", "VAULT_TOKEN",
            "SHOPIFY_API_KEY", "SHOPIFY_API_SECRET",
            "ANTHROPIC_API_KEY", "RESEND_API_KEY",
        ):
            monkeypatch.delenv(k, raising=False)
        result = summarize_real_mode()
        assert result == {k: "mock" for k in PREDICATES}

    def test_all_real_in_fully_provisioned_env(self, monkeypatch):
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_fullprovisioned_key_24")
        monkeypatch.setenv("VAULT_ADDR", "https://vault.graxia.ai")
        monkeypatch.setenv("VAULT_TOKEN", "hvs.real_token")
        monkeypatch.setenv("SHOPIFY_API_KEY", "real_key")
        monkeypatch.setenv("SHOPIFY_API_SECRET", "real_secret")
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-real-key-1234")
        monkeypatch.setenv("RESEND_API_KEY", "re_real_key_12345")
        result = summarize_real_mode()
        assert result == {k: "real" for k in PREDICATES}

    def test_mixed_env(self, monkeypatch):
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_mixed_provisioned")
        # vault unset
        monkeypatch.delenv("VAULT_ADDR", raising=False)
        monkeypatch.delenv("VAULT_TOKEN", raising=False)
        # shopify partial
        monkeypatch.setenv("SHOPIFY_API_KEY", "key")
        monkeypatch.delenv("SHOPIFY_API_SECRET", raising=False)
        # anthropic real
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-mixed-real-key")
        # resend unset
        monkeypatch.delenv("RESEND_API_KEY", raising=False)
        result = summarize_real_mode()
        assert result == {
            "stripe": "real",
            "vault": "mock",
            "shopify": "mock",
            "anthropic": "real",
            "resend": "mock",
        }


# ── safe_get_* accessors ──────────────────────────────────────────────


class TestSafeGetStripeClient:
    def test_raises_stripe_misconfigured_for_placeholder(self, monkeypatch):
        from revenue_os.services.sea.stripe_sdk import StripeMisconfigured

        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_xxx")
        with pytest.raises(StripeMisconfigured, match="mock mode"):
            safe_get_stripe_client("sk_test_xxx")

    def test_raises_for_unset_key(self, monkeypatch):
        from revenue_os.services.sea.stripe_sdk import StripeMisconfigured

        monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
        with pytest.raises(StripeMisconfigured):
            safe_get_stripe_client("")


class TestSafeGetVaultClient:
    def test_raises_for_localhost_placeholder(self, monkeypatch):
        from revenue_os.services.sea.vault_sdk import VaultMisconfigured

        monkeypatch.setenv("VAULT_ADDR", "http://localhost:8200")
        monkeypatch.setenv("VAULT_TOKEN", "hvs.xxx")
        with pytest.raises(VaultMisconfigured, match="mock mode"):
            safe_get_vault_client()

    def test_raises_for_unset_addr(self, monkeypatch):
        from revenue_os.services.sea.vault_sdk import VaultMisconfigured

        monkeypatch.delenv("VAULT_ADDR", raising=False)
        monkeypatch.delenv("VAULT_TOKEN", raising=False)
        with pytest.raises(VaultMisconfigured):
            safe_get_vault_client()


class TestSafeGetShopifyClient:
    def test_raises_in_mock_mode(self, monkeypatch):
        from revenue_os.services.sea.shopify_sdk import ShopifyShopConfig

        monkeypatch.delenv("SHOPIFY_API_KEY", raising=False)
        monkeypatch.delenv("SHOPIFY_API_SECRET", raising=False)
        cfg = ShopifyShopConfig(
            shop="test.myshopify.com",
            access_token="xxx",
            api_version="2025-01",
            scopes=("shopify.orders.read",),
            is_mock=False,
        )
        with pytest.raises(RuntimeError, match="mock mode"):
            safe_get_shopify_client(cfg)

    def test_returns_client_in_real_mode(self, monkeypatch):
        from revenue_os.services.sea.shopify_sdk import (
            ShopifyClient,
            ShopifyShopConfig,
        )

        monkeypatch.setenv("SHOPIFY_API_KEY", "real_key")
        monkeypatch.setenv("SHOPIFY_API_SECRET", "real_secret")
        cfg = ShopifyShopConfig(
            shop="test.myshopify.com",
            access_token="xxx",
            api_version="2025-01",
            scopes=("shopify.orders.read",),
            is_mock=False,
        )
        client = safe_get_shopify_client(cfg)
        assert isinstance(client, ShopifyClient)
        client.close()
