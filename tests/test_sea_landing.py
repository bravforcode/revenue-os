"""DB-free tests for GET /api/sea/reports/proof_to_profit.

The endpoint bundles tier pricing + real-mode status + landing copy
into a single response. No DB: calls the handler function directly
with a clean env, plus Pydantic schema validation.
"""
from __future__ import annotations

import pytest
from graxia.packages.revenue_os.api.sea.reports import (
    ProofToProfitLanding,
    proof_to_profit_landing,
)


class TestProofToProfitLandingSchema:
    def test_schema_requires_all_fields(self):
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            ProofToProfitLanding(headline="only headline")

    def test_schema_accepts_full_payload(self):
        from graxia.packages.revenue_os.api.sea.reports import TierPricing
        m = ProofToProfitLanding(
            headline="H1",
            subhead="sub",
            value_props=["a", "b", "c"],
            tiers=[TierPricing(
                tier="diagnostic",
                monthly_thb="4,900",
                annual_thb="48,804",
                annual_discount_pct="17%",
                description="desc",
            )],
            integrations={"stripe": "mock"},
            proof_metric="~฿395k MRR",
        )
        assert m.headline == "H1"
        assert len(m.value_props) == 3
        assert m.proof_metric.startswith("~฿395k")


@pytest.mark.asyncio
async def test_proof_to_profit_landing_returns_bundle(monkeypatch):
    """Handler returns headline + 3 value props + 3 tiers + 5 integrations."""
    # Clean env so integrations are deterministic (all mock)
    for k in (
        "STRIPE_SECRET_KEY", "VAULT_ADDR", "VAULT_TOKEN",
        "SHOPIFY_API_KEY", "SHOPIFY_API_SECRET",
        "ANTHROPIC_API_KEY", "RESEND_API_KEY",
    ):
        monkeypatch.delenv(k, raising=False)
    result = await proof_to_profit_landing()
    assert isinstance(result, ProofToProfitLanding)
    assert result.headline == "Prove your channel makes money before you scale it."
    assert "Money first" in result.subhead
    assert len(result.value_props) == 3
    assert [t.tier for t in result.tiers] == ["diagnostic", "pilot", "retainer"]
    assert set(result.integrations.keys()) == {
        "shopify", "stripe", "vault", "anthropic", "resend",
    }
    assert "395k" in result.proof_metric


@pytest.mark.asyncio
async def test_proof_to_profit_landing_tiers_match_tiers_endpoint(monkeypatch):
    """The tiers inside the bundle must equal GET /tiers output (same source)."""
    from graxia.packages.revenue_os.api.sea.reports import list_sea_tiers

    for k in (
        "STRIPE_SECRET_KEY", "VAULT_ADDR", "VAULT_TOKEN",
        "SHOPIFY_API_KEY", "SHOPIFY_API_SECRET",
        "ANTHROPIC_API_KEY", "RESEND_API_KEY",
    ):
        monkeypatch.delenv(k, raising=False)
    bundle = await proof_to_profit_landing()
    tiers = await list_sea_tiers()
    assert [t.tier for t in bundle.tiers] == [t.tier for t in tiers.tiers]
    assert [t.monthly_thb for t in bundle.tiers] == [t.monthly_thb for t in tiers.tiers]
    assert [t.annual_thb for t in bundle.tiers] == [t.annual_thb for t in tiers.tiers]


@pytest.mark.asyncio
async def test_proof_to_profit_landing_integrations_match_real_mode(monkeypatch):
    """Integrations inside the bundle must equal GET /real_mode output."""
    from graxia.packages.revenue_os.api.sea.reports import real_mode_status

    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_landing_bundle_key")
    monkeypatch.delenv("VAULT_ADDR", raising=False)
    monkeypatch.delenv("VAULT_TOKEN", raising=False)
    bundle = await proof_to_profit_landing()
    status = await real_mode_status()
    assert bundle.integrations == status.integrations
    assert bundle.integrations["stripe"] == "real"
    assert bundle.integrations["vault"] == "mock"
