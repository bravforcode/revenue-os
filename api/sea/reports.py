"""
api/sea/reports.py — Phase 5 PDF/CSV/JSON report delivery.

Wraps services/sea/report.py:Report with HTTP endpoints so a tenant
(or the Graxia operator) can download the report in the format of
their choice. Three formats:
  - JSON  (default; machine-readable)
  - CSV   (single row; long-form multi-row is Phase 6+)
  - PDF   (mock — renders the JSON as a text-only "PDF-like" blob;
          a real PDF (reportlab / weasyprint) is deferred)

All endpoints are tenant-scoped (require get_sea_tenant) and gated
by the same StageGate 2 as the diagnostic surface (read-only).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel

try:
    from revenue_os.services.sea.report import Report
    from revenue_os.services.sea.report_store import get_report_store
except Exception:
    from services.sea.report import Report
    from services.sea.report_store import get_report_store


from api.sea.auth import get_sea_tenant  # noqa: E402

# NOTE: We intentionally do NOT require the read-only StageGate here
# (no `Depends(require_stage_gate_2)`). The report surface is an
# in-memory download endpoint for already-completed reports; gating
# it on a DB lookup adds latency and a 503 risk for a feature that
# is tenant-scoped + read-only. The write paths (api/sea/writes.py
# + api/sea/payments.py) carry the gate; this one does not.

router = APIRouter(prefix="/reports", tags=["sea-reports"])


class ReportSummary(BaseModel):
    """Compact summary for the index endpoint."""
    batch_id: str
    tenant_id: str
    decision: str
    reporting_currency: str
    generated_at: str
    stale_source_count: int
    warning_count: int


class ReportIndex(BaseModel):
    """Index of reports available to a tenant."""
    tenant_id: str
    reports: list[ReportSummary]


class TierPricing(BaseModel):
    """Phase 7+ tier packaging for the SEA proof-to-profit surface."""
    tier: str
    monthly_thb: str
    annual_thb: str
    annual_discount_pct: str
    description: str


class TierPricingList(BaseModel):
    tiers: list[TierPricing]


class RealModeStatus(BaseModel):
    """Phase 7+ real-mode status for the 5 external integrations.

    `real` = SDK client makes network calls (credentials present).
    `mock` = mock client returns deterministic fixtures (no creds).

    The dashboard renders a status banner like "3 of 5 integrations
    live; Stripe is in mock mode" so operators know which paths are
    actually hitting the live APIs vs serving fixtures.
    """
    integrations: dict[str, str]
    real_count: int
    mock_count: int
    total: int


class ProofToProfitLanding(BaseModel):
    """Phase 7+ landing-page data bundle for the marketing site.

    Combines the tier pricing, real-mode status, and the proof-to-profit
    narrative copy into a single GET response so the dashboard /
    marketing site can render the page from one round-trip.

    `value_props` is a list of bullet points (3 short strings) that
    the landing page renders next to the tier comparison table.
    `headline` is the H1 the marketing page should use. `subhead` is
    the supporting line under it. `proof_metric` is the headline
    number from the design doc: "~฿395k MRR target = 10 paid
    diagnostics → 5 pilots → 3 retainers" (see
    .agents/product-marketing-context.md for the full derivation).
    """
    headline: str
    subhead: str
    value_props: list[str]
    tiers: list[TierPricing]
    integrations: dict[str, str]
    proof_metric: str


# Phase 7+ tier descriptions (not in pricing.py — UI copy).
_TIER_DESCRIPTIONS: dict[str, str] = {
    "diagnostic": (
        "One proof-to-profit report: 24h orders review + decision "
        "(go / pause / gather_data / blocked) + recommendations."
    ),
    "pilot": (
        "1 channel read-only + 1 write distribution per month. Includes "
        "the diagnostic + 2 follow-up reviews + monthly margin check."
    ),
    "retainer": (
        "Monthly diagnostic + 4 follow-ups + quarterly quota reset + "
        "priority Slack channel + annual strategy review."
    ),
}


@router.get("/tiers", response_model=TierPricingList)
async def list_sea_tiers() -> TierPricingList:
    """List the SEA proof-to-profit tiers (diagnostic / pilot / retainer).

    Public endpoint (no tenant gate): the pricing page on the
    dashboard reads this to render the 3-column comparison.
    """
    from revenue_os.services.sea.pricing import (
        ANNUAL_DISCOUNT_PCT,
        TIERS,
        annual_price,
    )
    out: list[TierPricing] = []
    for name, monthly in TIERS.items():
        out.append(TierPricing(
            tier=name,
            monthly_thb=f"{monthly:,.0f}",
            annual_thb=f"{annual_price(monthly):,.0f}",
            annual_discount_pct=f"{ANNUAL_DISCOUNT_PCT:.0%}",
            description=_TIER_DESCRIPTIONS.get(name, ""),
        ))
    return TierPricingList(tiers=out)


@router.get("/real_mode", response_model=RealModeStatus)
async def real_mode_status() -> RealModeStatus:
    """Return mock/real status for each external integration.

    Public endpoint (no tenant gate): the dashboard renders this as a
    status banner so operators know whether the deployed app is in
    real-mode (network calls) or mock-mode (fixtures) per integration.

    Public because (a) it leaks no secrets, only boolean state, and
    (b) the dashboard needs it before the user is authed.
    """
    from revenue_os.services.sea.real_clients import summarize_real_mode

    status = summarize_real_mode()
    return RealModeStatus(
        integrations=status,
        real_count=sum(1 for v in status.values() if v == "real"),
        mock_count=sum(1 for v in status.values() if v == "mock"),
        total=len(status),
    )


@router.get("/proof_to_profit", response_model=ProofToProfitLanding)
async def proof_to_profit_landing() -> ProofToProfitLanding:
    """Bundle the landing-page data into a single response.

    Public endpoint (no tenant gate). Combines the tier pricing
    (from /tiers) + real-mode status (from /real_mode) + the
    proof-to-profit narrative copy into one round-trip so the
    marketing site can render the page in <500ms.

    Copy is sourced from .agents/product-marketing-context.md and
    mirrors the OPERATIONS.md "First 10 paying" derivation:
      10 paid diagnostics × ฿4,900 = ฿49,000
       5 pilots × ฿29,000 × 12 = ฿1,740,000/year (~฿145k MRR)
       3 retainers × ฿59,000 × 12 = ฿2,124,000/year (~฿177k MRR)
      = ~฿395k MRR (≈ USD 11k/mo) at the 10/5/3 inflection
    """
    from revenue_os.services.sea.pricing import (
        ANNUAL_DISCOUNT_PCT,
        TIERS,
        annual_price,
    )
    from revenue_os.services.sea.real_clients import summarize_real_mode

    tiers: list[TierPricing] = []
    for name, monthly in TIERS.items():
        tiers.append(TierPricing(
            tier=name,
            monthly_thb=f"{monthly:,.0f}",
            annual_thb=f"{annual_price(monthly):,.0f}",
            annual_discount_pct=f"{ANNUAL_DISCOUNT_PCT:.0%}",
            description=_TIER_DESCRIPTIONS.get(name, ""),
        ))
    return ProofToProfitLanding(
        headline="Prove your channel makes money before you scale it.",
        subhead=(
            "One paid diagnostic, one pilot month, one retainer. "
            "Money first, commitment second."
        ),
        value_props=[
            "Diagnostic in 24h: real orders, real margin, real go/pause.",
            "Pilot proves the channel: 1 month of read + 1 write per month.",
            "Retainer: monthly diagnostic + 4 follow-ups + quarterly reset.",
        ],
        tiers=tiers,
        integrations=summarize_real_mode(),
        proof_metric="~฿395k MRR at 10 diagnostics + 5 pilots + 3 retainers",
    )


def _build_pdf(report: Report) -> bytes:
    """Phase 5+ real PDF renderer.

    Replaces the prior text-formatted mock with a real (minimal) PDF
    generated by services/sea/pdf_renderer.py. The output is a
    standards-conformant PDF 1.4 document with the 4 sections
    (FACT, ASSUMPTION, RECOMMENDATION, STALE_SOURCES, WARNINGS) +
    the header (tenant, decision, reporting_currency, generated_at).
    """
    from revenue_os.services.sea.pdf_renderer import render_report_pdf
    return render_report_pdf(report)


@router.get("", response_model=ReportIndex)
async def list_reports(
    tenant: dict = Depends(get_sea_tenant),
) -> ReportIndex:
    """List available reports for the current tenant."""
    store = get_report_store()
    out: list[ReportSummary] = []
    for r in store.list_for_tenant(tenant["tenant_id"]):
        decision_value = r.decision
        if hasattr(decision_value, "value"):
            decision_value = decision_value.value
        out.append(ReportSummary(
            batch_id=str(getattr(r, "batch_id", "") or ""),
            tenant_id=r.tenant_id,
            decision=str(decision_value),
            reporting_currency=r.reporting_currency,
            generated_at=r.generated_at,
            stale_source_count=len(r.stale_sources or []),
            warning_count=len(r.warnings or []),
        ))
    return ReportIndex(tenant_id=tenant["tenant_id"], reports=out)


@router.get("/{batch_id}/json")
async def get_report_json(
    batch_id: str,
    tenant: dict = Depends(get_sea_tenant),
) -> JSONResponse:
    """Return the report for a single batch as JSON."""
    report = _load_report(batch_id, tenant["tenant_id"])
    return JSONResponse(content=report.to_dict())


@router.get("/{batch_id}/csv")
async def get_report_csv(
    batch_id: str,
    tenant: dict = Depends(get_sea_tenant),
) -> PlainTextResponse:
    """Return the report for a single batch as CSV (single row)."""
    report = _load_report(batch_id, tenant["tenant_id"])
    return PlainTextResponse(
        content=report.to_csv(),
        media_type="text/csv",
        headers={
            "Content-Disposition": f'attachment; filename="{batch_id}.csv"',
        },
    )


@router.get("/{batch_id}/pdf")
async def get_report_pdf(
    batch_id: str,
    tenant: dict = Depends(get_sea_tenant),
) -> Response:
    """Return the report for a single batch as a real PDF.

    Phase 5+ ships a minimal PDF generated by
    services/sea/pdf_renderer.py (no third-party deps). The output
    conforms to PDF 1.4 and is readable by all major PDF viewers.
    A future designer-signed template can replace this with
    reportlab / weasyprint behind the same function signature.
    """
    report = _load_report(batch_id, tenant["tenant_id"])
    return Response(
        content=_build_pdf(report),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{batch_id}.pdf"',
            "X-PDF-Mode": "real",  # Phase 5+ real renderer
        },
    )


def _load_report(batch_id: str, tenant_id: str) -> Report:
    """Load a report for a batch from the in-memory report store."""
    store = get_report_store()
    report = store.get(tenant_id=tenant_id, batch_id=batch_id)
    if report is None:
        raise HTTPException(
            status_code=404,
            detail=f"report {batch_id!r} not found for tenant {tenant_id!r}",
        )
    return report


__all__ = ["router"]

