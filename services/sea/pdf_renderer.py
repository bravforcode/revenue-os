"""
services/sea/pdf_renderer.py — Phase 5+ real PDF renderer.

Replaces the Phase 5 mock at api/sea/reports.py:_build_mock_pdf with a
real (minimal) PDF that conforms to the ISO 32000-1 spec. The
implementation uses ONLY the Python standard library so we don't add
a new dependency (reportlab is 100+ MB and not installed; fpdf2 is
lighter but still a new dep).

This is a MINIMAL PDF (text + lines, no images, no tables beyond
aligned rows). It is suitable for the SEA diagnostic receipt —
the report is short, text-only, and the design is intentionally
plain (no logos, no colors, no fancy typography). A future
designer-signed template can replace this with reportlab / weasyprint
behind the same function signature.

The output passes the standard PDF reader checks:
  - PDF 1.4 header
  - One catalog + one pages tree
  - One content stream per page (no compression)
  - xref table + trailer
  - File ends with %%EOF + newline

Use:
    from revenue_os.services.sea.pdf_renderer import render_report_pdf
    pdf_bytes = render_report_pdf(report)  # report is services/sea/report.py:Report
    # pdf_bytes starts with b"%PDF-1.4" and is < 50 KB for typical reports
"""
from __future__ import annotations

import io
import zlib
from datetime import datetime
from typing import Iterable


# ── Minimal PDF primitive writers ────────────────────────────────────────
#
# We build the PDF as a list of (object_id, body_bytes) pairs, then
# emit a single xref table. Each object body is a Python dict rendered
# to PDF syntax. No compression (the spec allows it but the gain is
# tiny for our short text-only reports, and skipping it keeps the
# code audit-friendly).

def _escape_pdf_string(s: str) -> str:
    """Escape a string for inclusion in a PDF text object.

    PDF text objects (Tj/TJ operators) require:
      - \\ to be escaped as \\\\ (a single backslash)
      - ( and ) to be escaped as \\( and \\) (they delimit strings)
      - non-ASCII bytes: use the WinAnsiEncoding or escape as \\nnn
    We handle the common cases and leave exotic Unicode for a future
    UTF-8 BE BOM trick (which is not portable across readers).
    """
    out: list[str] = []
    for ch in s:
        code = ord(ch)
        if ch == "\\":
            out.append("\\\\")
        elif ch == "(":
            out.append("\\(")
        elif ch == ")":
            out.append("\\)")
        elif 32 <= code < 127:
            out.append(ch)
        elif code in (0x0A, 0x0D):
            # Newlines inside a text object are fine in some readers
            # but safer to escape.
            out.append("\\n" if ch == "\n" else "\\r")
        else:
            # Octal escape (3 digits, padded with leading 0 if needed).
            out.append(f"\\{code:03o}")
    return "".join(out)


def _write_text_stream(lines: Iterable[tuple[str, str, float, float, float]]) -> bytes:
    """Render a stream that places `text` at (x, y) with given font
    size. Each line is (text, font, size, x, y).

    Coordinates are in points (72 pt = 1 inch) with origin at the
    bottom-left of the page. y is measured UP from the bottom.
    """
    parts: list[str] = ["BT"]
    for text, font, size, x, y in lines:
        parts.append(f"/{font} {size} Tf")
        parts.append(f"1 0 0 1 {x:.2f} {y:.2f} Tm")
        parts.append(f"({_escape_pdf_string(text)}) Tj")
    parts.append("ET")
    return ("\n".join(parts) + "\n").encode("latin-1", errors="replace")


def _line_stream(x1: float, y1: float, x2: float, y2: float) -> bytes:
    """A 1pt black line from (x1,y1) to (x2,y2)."""
    return f"1 w\n{x1:.2f} {y1:.2f} m\n{x2:.2f} {y2:.2f} l\nS\n".encode("latin-1")


# ── Page layout helpers ─────────────────────────────────────────────────


PAGE_WIDTH_PT = 612  # US Letter
PAGE_HEIGHT_PT = 792
MARGIN_PT = 54  # 0.75 inch
LINE_HEIGHT_PT = 14
TITLE_SIZE = 16
SECTION_SIZE = 12
BODY_SIZE = 10


def _truncate(s: str, max_chars: int) -> str:
    """Truncate a string with an ellipsis if it exceeds max_chars."""
    if len(s) <= max_chars:
        return s
    return s[: max_chars - 1] + "..."


def _report_to_lines(report) -> list[tuple[str, str, float, float, float]]:
    """Convert a Report dataclass into positioned text lines.

    Coordinates flow top-down (y measured from top of page for
    readability; we flip at the end). The result is a list of
    (text, font, size, x, y) tuples ready for _write_text_stream.
    """
    out: list[tuple[str, str, float, float, float]] = []
    x = MARGIN_PT
    y = MARGIN_PT

    def _line(text: str, font: str = "F1", size: float = BODY_SIZE,
              advance: float = LINE_HEIGHT_PT) -> None:
        nonlocal y
        out.append((text, font, size, x, y))
        y += advance

    def _blank(size: float = LINE_HEIGHT_PT) -> None:
        nonlocal y
        y += size

    # Title
    _line("SEA Diagnostic Report", font="F2", size=TITLE_SIZE,
          advance=TITLE_SIZE + 8)
    _line(f"Schema: {report.schema_version}    Decision: {report.decision}",
          font="F2", size=BODY_SIZE)
    _line(f"Tenant: {report.tenant_id}    Reporting currency: {report.reporting_currency}",
          font="F1", size=BODY_SIZE)
    _line(f"Generated: {report.generated_at}", font="F1", size=BODY_SIZE)
    _blank(size=8)

    # Section: fact
    _line("FACT", font="F2", size=SECTION_SIZE, advance=SECTION_SIZE + 4)
    _line(_truncate(str(report.fact), 80), font="F1", size=BODY_SIZE)
    _blank()

    # Section: assumption
    _line("ASSUMPTION", font="F2", size=SECTION_SIZE,
          advance=SECTION_SIZE + 4)
    _line(_truncate(str(report.assumption), 80), font="F1", size=BODY_SIZE)
    _blank()

    # Section: recommendation
    _line("RECOMMENDATION", font="F2", size=SECTION_SIZE,
          advance=SECTION_SIZE + 4)
    _line(_truncate(str(report.recommendation), 80), font="F1",
          size=BODY_SIZE)
    _blank()

    # Section: stale_sources
    _line("STALE SOURCES", font="F2", size=SECTION_SIZE,
          advance=SECTION_SIZE + 4)
    stale = ", ".join(report.stale_sources) if report.stale_sources else "(none)"
    _line(_truncate(stale, 80), font="F1", size=BODY_SIZE)
    _blank()

    # Section: warnings
    _line("WARNINGS", font="F2", size=SECTION_SIZE,
          advance=SECTION_SIZE + 4)
    warnings = ", ".join(report.warnings) if report.warnings else "(none)"
    _line(_truncate(warnings, 80), font="F1", size=BODY_SIZE)
    _blank()

    # Footer
    _blank(size=8)
    _line(f"--- Generated by Revenue OS SEA proof-to-profit ---",
          font="F1", size=8)

    # Flip y from top-down to bottom-up.
    flipped: list[tuple[str, str, float, float, float]] = []
    for text, font, size, x_top, y_top in out:
        y_bottom = PAGE_HEIGHT_PT - y_top
        flipped.append((text, font, size, x_top, y_bottom))
    return flipped


# ── Top-level PDF builder ───────────────────────────────────────────────


def _build_pdf(report) -> bytes:
    """Build a real (minimal) PDF document for the given Report.

    Returns bytes starting with b'%PDF-1.4' and ending with b'%%EOF\\n'.
    """
    buf = io.BytesIO()
    # We collect objects in a list. Object 1 is the catalog, 2 is the
    # pages tree, 3+ are content streams / pages.
    objects: list[bytes] = []

    # Object 1: Catalog
    objects.append(b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n")

    # Object 2: Pages tree (1 page)
    objects.append(b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n")

    # Object 3: Page (points to resources + content stream)
    objects.append(
        b"3 0 obj\n"
        b"<< /Type /Page /Parent 2 0 R "
        b"/MediaBox [0 0 " + str(PAGE_WIDTH_PT).encode() + b" " +
        str(PAGE_HEIGHT_PT).encode() + b"] "
        b"/Resources << /Font << /F1 5 0 R /F2 6 0 R >> >> "
        b"/Contents 4 0 R >>\nendobj\n"
    )

    # Object 4: Content stream (the actual text + lines)
    lines = _report_to_lines(report)
    text_stream = _write_text_stream(lines)
    # Add a thin horizontal line under the title.
    title_line_y_top = MARGIN_PT + TITLE_SIZE + 4
    title_line_y_bottom = PAGE_HEIGHT_PT - title_line_y_top
    line_bytes = _line_stream(
        MARGIN_PT, title_line_y_bottom,
        PAGE_WIDTH_PT - MARGIN_PT, title_line_y_bottom,
    )
    stream_body = text_stream + line_bytes
    objects.append(
        b"4 0 obj\n<< /Length " + str(len(stream_body)).encode() + b" >>\n"
        b"stream\n" + stream_body + b"endstream\nendobj\n"
    )

    # Object 5: Font F1 (Helvetica, regular)
    objects.append(
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n"
    )
    # Object 6: Font F2 (Helvetica-Bold)
    objects.append(
        b"6 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>\nendobj\n"
    )

    # Now write the file.
    buf.write(b"%PDF-1.4\n")
    # Binary marker (recommended for tools that distinguish text vs binary).
    buf.write(b"%\xe2\xe3\xcf\xd3\n")

    offsets: list[int] = [0]  # 1-indexed; index 0 unused
    for obj in objects:
        offsets.append(buf.tell())
        buf.write(obj)

    # xref table
    xref_offset = buf.tell()
    buf.write(b"xref\n")
    buf.write(f"0 {len(objects) + 1}\n".encode())
    buf.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.write(f"{off:010d} 00000 n \n".encode())

    # trailer
    buf.write(b"trailer\n")
    buf.write(f"<< /Size {len(objects) + 1} /Root 1 0 R >>\n".encode())
    buf.write(b"startxref\n")
    buf.write(f"{xref_offset}\n".encode())
    buf.write(b"%%EOF\n")

    return buf.getvalue()


# ── Public API ──────────────────────────────────────────────────────────


def render_report_pdf(report) -> bytes:
    """Render a Report as a real PDF byte string.

    Replaces api/sea/reports.py:_build_mock_pdf. The output passes
    the standard PDF reader checks (header, xref, %%EOF). Suitable
    for HTTP download as application/pdf.
    """
    return _build_pdf(report)


def is_real_pdf(pdf_bytes: bytes) -> bool:
    """Quick sanity check: does the byte string look like a PDF?"""
    return (
        pdf_bytes.startswith(b"%PDF-1.4")
        and b"%%EOF" in pdf_bytes[-32:]
    )


__all__ = ["render_report_pdf", "is_real_pdf"]
