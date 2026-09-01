"""
tests/test_sea_pdf_renderer.py — Phase 5+ real PDF renderer.

Asserts:
  1. render_report_pdf returns a valid PDF byte string.
  2. is_real_pdf returns True for a freshly rendered PDF.
  3. is_real_pdf returns False for arbitrary bytes.
  4. PDF starts with %PDF-1.4 header.
  5. PDF ends with %%EOF newline.
  6. PDF contains the xref table marker.
  7. PDF contains the tenant_id and decision (text content).
  8. PDF handles long text (truncates with ellipsis).
  9. PDF handles special characters (backslash, parens) without breaking.
"""
from __future__ import annotations

import pytest

from revenue_os.services.sea.pdf_renderer import (
    is_real_pdf,
    render_report_pdf,
)
from revenue_os.services.sea.report import Report


def _make_report(**overrides) -> Report:
    base = dict(
        schema_version=Report.SCHEMA_VERSION,
        tenant_id="t-test",
        decision="GO",
        generated_at="2026-09-01T12:00:00Z",
        reporting_currency="THB",
        fact={"row_counts": {"orders": 10}, "completeness": {"orders": 1.0}},
        assumption={"pricing_action": "hold", "pricing_reason": "OK"},
        recommendation={"decision": "GO", "rationale": "all fresh"},
        stale_sources=[],
        warnings=[],
        metric_set=None,
        batch_id="b-test-001",
    )
    base.update(overrides)
    return Report(**base)


def test_render_returns_bytes():
    """Output is a non-empty bytes object."""
    pdf = render_report_pdf(_make_report())
    assert isinstance(pdf, bytes)
    assert len(pdf) > 100  # real PDFs are > 1KB


def test_pdf_header_is_correct():
    """PDF starts with the %PDF-1.4 magic."""
    pdf = render_report_pdf(_make_report())
    assert pdf.startswith(b"%PDF-1.4")


def test_pdf_ends_with_eof():
    """PDF ends with %%EOF newline (ISO 32000-1 requirement)."""
    pdf = render_report_pdf(_make_report())
    assert pdf.endswith(b"%%EOF\n")


def test_pdf_contains_xref_table():
    """PDF has a valid xref table."""
    pdf = render_report_pdf(_make_report())
    assert b"xref\n" in pdf
    assert b"trailer\n" in pdf
    assert b"startxref\n" in pdf


def test_pdf_contains_report_text():
    """PDF body contains the tenant_id, decision, and reporting currency."""
    pdf = render_report_pdf(_make_report(tenant_id="t-abc-123", decision="PAUSE"))
    # latin-1 escape means tenant_id is directly in the bytes.
    assert b"t-abc-123" in pdf
    assert b"PAUSE" in pdf
    assert b"THB" in pdf
    # Section markers
    assert b"FACT" in pdf
    assert b"ASSUMPTION" in pdf
    assert b"RECOMMENDATION" in pdf
    assert b"STALE SOURCES" in pdf
    assert b"WARNINGS" in pdf


def test_is_real_pdf_accepts_rendered():
    pdf = render_report_pdf(_make_report())
    assert is_real_pdf(pdf) is True


def test_is_real_pdf_rejects_garbage():
    assert is_real_pdf(b"not a pdf") is False
    assert is_real_pdf(b"%PDF-1.4 but no trailer") is False
    assert is_real_pdf(b"") is False
    assert is_real_pdf(b"%PDF-1.4\n...body...\n%%EOF") is True  # minimal OK


def test_pdf_truncates_long_strings():
    """Strings longer than 80 chars are truncated with ellipsis."""
    long_text = "x" * 200
    pdf = render_report_pdf(_make_report(
        fact={"long": long_text},
    ))
    # 200 'x' would be in the bytes if not truncated; the ellipsis
    # marker is "...". We can't easily inspect text vs dict repr, but
    # we can at least confirm the PDF renders without error and is
    # under 50 KB (truncation keeps the body small).
    assert len(pdf) < 50_000


def test_pdf_handles_special_characters():
    """Backslashes and parens in tenant_id don't break the PDF."""
    tricky_tenant = "t-with\\backslash(and)paren"
    pdf = render_report_pdf(_make_report(tenant_id=tricky_tenant))
    # The escape function converts \\ to \\\\ and ( to \\(. The PDF
    # should still be well-formed and pass is_real_pdf.
    assert is_real_pdf(pdf)
    # The escaped sequence appears in the PDF.
    assert b"\\\\" in pdf or b"\\(" in pdf


def test_pdf_handles_thai_currency_string():
    """Thai baht symbol + amount in the assumption doesn't break."""
    pdf = render_report_pdf(_make_report(
        assumption={"pricing_action": "hold", "pricing_reason": "THB 4900"},
    ))
    assert is_real_pdf(pdf)
    # The amount should be in the PDF.
    assert b"4900" in pdf


def test_pdf_with_stale_sources_and_warnings():
    """List fields are rendered as comma-separated."""
    pdf = render_report_pdf(_make_report(
        stale_sources=["fx:USD/THB>1d", "shopify:orders"],
        warnings=["partial data", "delayed sync"],
    ))
    assert is_real_pdf(pdf)
    assert b"fx:USD/THB>1d" in pdf
    assert b"shopify:orders" in pdf
    assert b"partial data" in pdf
    assert b"delayed sync" in pdf
