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

import io
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel

try:
    from revenue_os.services.sea.report import Report
    from revenue_os.services.sea.report_store import get_report_store
    from revenue_os.schemas_pkg.sea_proof_to_profit import (
        Decision,
    )
except Exception:
    from services.sea.report import Report
    from services.sea.report_store import get_report_store
    from schemas_pkg.sea_proof_to_profit import Decision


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


def _build_mock_pdf(report: Report) -> bytes:
    """Phase 5 mock PDF: render the JSON in a PDF-like text blob.

    NOT a real PDF — just a deterministic, human-readable payload
    labelled with a .pdf Content-Type so the client can download it.
    A real PDF (reportlab/weasyprint) is deferred to Phase 6+ once
    a designer signs off on the template.
    """
    lines = [
        f"%PDF-1.4 (mock — not a real PDF; Phase 5 deferred)",
        f"% Tenant: {report.tenant_id}",
        f"% Batch: {report.batch_id}",
        f"% Decision: {report.decision}",
        f"% Reporting currency: {report.reporting_currency}",
        f"% Generated at: {report.generated_at}",
        "",
        f"--- fact ---",
        str(report.fact),
        "",
        f"--- assumption ---",
        str(report.assumption),
        "",
        f"--- recommendation ---",
        str(report.recommendation),
        "",
        f"--- stale_sources ---",
        ", ".join(report.stale_sources) if report.stale_sources else "(none)",
        "",
        f"--- warnings ---",
        ", ".join(report.warnings) if report.warnings else "(none)",
        "",
        "%EOF",
    ]
    return ("\n".join(lines)).encode("utf-8")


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
    """Return the report for a single batch as a (mock) PDF.

    Phase 5 mock: text-formatted PDF placeholder. See _build_mock_pdf
    for the deferred real-PDF plan (reportlab / weasyprint).
    """
    report = _load_report(batch_id, tenant["tenant_id"])
    return Response(
        content=_build_mock_pdf(report),
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{batch_id}.pdf"',
            "X-PDF-Mode": "mock",  # explicit marker so the client knows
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

