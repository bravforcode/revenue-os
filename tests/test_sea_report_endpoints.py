"""
tests/test_sea_report_endpoints.py — Phase 5 PDF/CSV/JSON report delivery.

Asserts:
  1. ReportStore is process-singleton; put/get round-trips.
  2. report_store scopes by tenant (cross-tenant get returns None).
  3. Report list sorts by generated_at desc.
  4. Report.reset() clears scoped state.
  5. /api/sea/reports returns tenant's reports.
  6. /api/sea/reports/{batch_id}/json returns the report.
  7. /api/sea/reports/{batch_id}/csv returns CSV with content-disposition.
  8. /api/sea/reports/{batch_id}/pdf returns a mock-PDF blob.
  9. Unknown batch -> 404.
  10. Endpoints reachable at /api/sea/... (no doubled prefix).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from revenue_os.services.sea.report import Report
from revenue_os.services.sea.report_store import (
    ReportStore,
    get_report_store,
)


def _make_report(tenant_id: str = "t-1", batch_id: str | None = None,
                 decision: str = "GO") -> Report:
    return Report(
        schema_version=Report.SCHEMA_VERSION,
        tenant_id=tenant_id,
        decision=decision,
        generated_at=datetime.now(tz=UTC).isoformat(),
        reporting_currency="THB",
        fact={"row_counts": {"orders": 10}, "completeness": {"orders": 1.0}},
        assumption={"pricing_action": "hold", "pricing_reason": "OK"},
        recommendation={"decision": decision, "rationale": "all fresh"},
        stale_sources=[],
        warnings=[],
        metric_set=None,
        batch_id=batch_id or uuid.uuid4().hex,
    )


# ── Unit tests: ReportStore ────────────────────────────────────────────


def test_store_put_and_get():
    """put() returns the batch_id; get() round-trips."""
    store = ReportStore()
    report = _make_report(batch_id="b-1")
    out_id = store.put(report)
    assert out_id == "b-1"
    got = store.get(tenant_id="t-1", batch_id="b-1")
    assert got is not None
    assert got.batch_id == "b-1"
    assert got.tenant_id == "t-1"


def test_store_get_unknown_returns_none():
    """Unknown (tenant, batch) -> None (not KeyError)."""
    store = ReportStore()
    assert store.get(tenant_id="t-1", batch_id="missing") is None


def test_store_tenant_scoping():
    """t-A's batch is invisible to t-B."""
    store = ReportStore()
    store.put(_make_report(tenant_id="t-A", batch_id="b-A"))
    store.put(_make_report(tenant_id="t-B", batch_id="b-B"))
    assert store.get(tenant_id="t-A", batch_id="b-B") is None
    assert store.get(tenant_id="t-B", batch_id="b-A") is None
    assert store.get(tenant_id="t-A", batch_id="b-A") is not None
    assert store.get(tenant_id="t-B", batch_id="b-B") is not None


def test_store_list_sorts_descending_by_generated_at():
    """Most recent report first."""
    store = ReportStore()
    old = _make_report(tenant_id="t-1", batch_id="old")
    new = _make_report(tenant_id="t-1", batch_id="new")
    store.put(old)
    store.put(new)
    rows = store.list_for_tenant("t-1")
    assert len(rows) == 2
    assert rows[0].batch_id == "new"  # generated later
    assert rows[1].batch_id == "old"


def test_store_reset_clears_scoped_state():
    """reset(tenant_id='t-A') leaves t-B's data alone."""
    store = ReportStore()
    store.put(_make_report(tenant_id="t-A", batch_id="b-A"))
    store.put(_make_report(tenant_id="t-B", batch_id="b-B"))
    store.reset(tenant_id="t-A")
    assert store.get(tenant_id="t-A", batch_id="b-A") is None
    assert store.get(tenant_id="t-B", batch_id="b-B") is not None


def test_global_singleton_returns_same_instance():
    """get_report_store() is a process-singleton."""
    assert get_report_store() is get_report_store()


# ── Endpoint tests (require DB + app) ──────────────────────────────────


@pytest.fixture
def sea_app(db_session):
    """Minimal FastAPI app for the SEA report endpoints.

    We do NOT use `api.main.create_app()` here because that app
    imports the full router set (orders/products/webhooks/...) whose
    `get_db` dependency shadows our override. The report endpoints
    are pure in-memory and need only `get_sea_tenant` + StageGate;
    so we mount them on a fresh app to keep the dependency tree small.
    """
    from fastapi import FastAPI
    from graxia.packages.revenue_os.db import get_db

    from api.sea.reports import router as reports_router

    app = FastAPI(title="SEA Reports Test App")

    async def _override_get_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_get_db
    app.include_router(reports_router, prefix="/api/sea")
    return app


@pytest.fixture
async def sea_client(sea_app):
    from httpx import ASGITransport, AsyncClient
    transport = ASGITransport(app=sea_app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        yield client


@pytest.fixture(autouse=True)
def _seed_store():
    """Each test starts with a clean report store for t-internal-proof."""
    get_report_store().reset(tenant_id="t-internal-proof")
    yield
    get_report_store().reset(tenant_id="t-internal-proof")


@pytest.mark.anyio
async def test_reports_list_empty(sea_client):
    """No reports stored -> empty list."""
    resp = await sea_client.get("/api/sea/reports")
    assert resp.status_code == 200
    body = resp.json()
    assert body["tenant_id"] == "t-internal-proof"
    assert body["reports"] == []


@pytest.mark.anyio
async def test_reports_list_returns_seeded(sea_client):
    """Seeded report -> appears in list with correct decision + counts."""
    r = _make_report(tenant_id="t-internal-proof", batch_id="b-1",
                    decision="GATHER_DATA")
    # Inject stale_sources + warnings to count
    r = Report(
        **{**r.__dict__,
           "stale_sources": ["fx:USD/THB>1d"],
           "warnings": ["partial data"]}
    )
    get_report_store().put(r)

    resp = await sea_client.get("/api/sea/reports")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["reports"]) == 1
    summary = body["reports"][0]
    assert summary["batch_id"] == "b-1"
    assert summary["decision"] == "GATHER_DATA"
    assert summary["stale_source_count"] == 1
    assert summary["warning_count"] == 1


@pytest.mark.anyio
async def test_reports_json_endpoint(sea_client):
    """/json returns the report payload."""
    r = _make_report(tenant_id="t-internal-proof", batch_id="b-json")
    get_report_store().put(r)
    resp = await sea_client.get("/api/sea/reports/b-json/json")
    assert resp.status_code == 200
    body = resp.json()
    assert body["batch_id"] == "b-json"
    assert body["tenant_id"] == "t-internal-proof"


@pytest.mark.anyio
async def test_reports_csv_endpoint(sea_client):
    """/csv returns text/csv with Content-Disposition: attachment."""
    r = _make_report(tenant_id="t-internal-proof", batch_id="b-csv")
    get_report_store().put(r)
    resp = await sea_client.get("/api/sea/reports/b-csv/csv")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers["content-type"]
    assert "attachment" in resp.headers["content-disposition"]
    assert "b-csv.csv" in resp.headers["content-disposition"]
    # Body should have at least the header row from to_csv()
    assert "schema_version" in resp.text


@pytest.mark.anyio
async def test_reports_pdf_endpoint(sea_client):
    """/pdf returns a real PDF blob (PDF 1.4) with X-PDF-Mode: real."""
    r = _make_report(tenant_id="t-internal-proof", batch_id="b-pdf")
    get_report_store().put(r)
    resp = await sea_client.get("/api/sea/reports/b-pdf/pdf")
    assert resp.status_code == 200
    assert "application/pdf" in resp.headers["content-type"]
    assert resp.headers["X-PDF-Mode"] == "real"
    # The body is a real PDF (PDF 1.4 header + %%EOF).
    assert resp.text.startswith("%PDF-1.4")
    assert resp.text.endswith("%%EOF\n")
    # The PDF body contains the report data.
    assert "SEA Diagnostic Report" in resp.text
    assert "t-internal-proof" in resp.text


@pytest.mark.anyio
async def test_reports_unknown_batch_returns_404(sea_client):
    """Unknown batch_id -> 404."""
    resp = await sea_client.get("/api/sea/reports/missing-batch/json")
    assert resp.status_code == 404


@pytest.mark.anyio
async def test_reports_path_no_double_prefix(sea_client):
    """Regression: /api/sea/reports reachable (NOT /api/sea/api/sea/...)."""
    resp = await sea_client.get("/api/sea/reports")
    assert resp.status_code == 200  # 404 would mean doubled prefix
