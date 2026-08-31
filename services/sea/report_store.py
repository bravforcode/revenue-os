"""
services/sea/report_store.py — Phase 5 in-memory report registry.

The DiagnosticQueue (services/sea/diagnostic_queue.py) tracks pending +
in-flight diagnostic batches in a per-process list. The report store
extends that with a parallel "completed reports" registry so the
PDF/CSV/JSON endpoints (api/sea/reports.py) can serve downloads.

Phase 5 mock: process-singleton in-memory dict. A real implementation
will persist reports to a storage layer (S3 / Postgres JSONB /
file-store) keyed by (tenant_id, batch_id) and stream them out.
"""
from __future__ import annotations

import threading
import uuid
from typing import Optional

try:
    from revenue_os.services.sea.report import Report
except Exception:  # non-pytest execution context
    from services.sea.report import Report


class ReportStore:
    """Per-process report registry.

    Key: (tenant_id, batch_id) -> Report
    The lock is per-instance; in production this becomes a unique
    constraint on (tenant_id, batch_id) in a JSONB column.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._by_tenant_batch: dict[tuple[str, str], Report] = {}

    def put(self, report: Report) -> str:
        """Store a report. Returns the batch_id (or generates one if missing)."""
        batch_id = str(getattr(report, "batch_id", None) or uuid.uuid4().hex)
        with self._lock:
            self._by_tenant_batch[(report.tenant_id, batch_id)] = report
        return batch_id

    def get(self, tenant_id: str, batch_id: str) -> Optional[Report]:
        """Look up a report. Returns None if missing."""
        with self._lock:
            return self._by_tenant_batch.get((tenant_id, batch_id))

    def list_for_tenant(self, tenant_id: str) -> list[Report]:
        """List all reports for a tenant, sorted by generated_at desc."""
        with self._lock:
            rows = [r for (tid, _), r in self._by_tenant_batch.items()
                    if tid == tenant_id]
        rows.sort(key=lambda r: r.generated_at, reverse=True)
        return rows

    def reset(self, tenant_id: Optional[str] = None) -> None:
        """Test helper: clear state, optionally scoped to a tenant."""
        with self._lock:
            if tenant_id is None:
                self._by_tenant_batch.clear()
            else:
                keys = [k for k in self._by_tenant_batch if k[0] == tenant_id]
                for k in keys:
                    del self._by_tenant_batch[k]


# Process-singleton instance (mirrors the DiagnosticQueue singleton).
_store = ReportStore()


def get_report_store() -> ReportStore:
    """Return the process-singleton report store."""
    return _store


__all__ = ["ReportStore", "get_report_store"]
