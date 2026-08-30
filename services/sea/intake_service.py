"""
services/sea/intake_service.py — DB-bound intake + decision glue.

Phase 1's `core/sea/intake.py` is pure-Python (CSV → OrderSnapshot).
This module is the DB-bound version that:
  - takes the row_count from Phase 1 intake
  - runs the decision_engine.decide() against fresh data
  - emits pricing.margin_computed + decision_completed audit events
  - returns the TenantDecision for the report writer

Phase 3 wiring: the API layer (api/sea/diagnostics.py) calls
``intake_and_decide()`` after enqueue, then ``worker/tasks/
sea_paid_diagnostic.py`` picks the batch up. The intake_and_decide()
call is the bridge between Phase 1 (intake) and Phase 2 (decision).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence

try:
    from revenue_os.core.sea.idempotency import compute_batch_checksum
    from revenue_os.core.sea.intake import (
        IntakeResult,
        default_reporting_config,
    )
    from revenue_os.schemas_pkg.sea_proof_to_profit import Decision
    from revenue_os.services.sea.decision_engine import (
        TenantDecision,
        decide,
    )
    from revenue_os.services.sea.pricing import (
        PRICE_PER_DIAGNOSTIC_THB,
    )
except Exception:
    from core.sea.idempotency import compute_batch_checksum
    from core.sea.intake import (
        IntakeResult,
        default_reporting_config,
    )
    from schemas_pkg.sea_proof_to_profit import Decision
    from services.sea.decision_engine import (
        TenantDecision,
        decide,
    )
    from services.sea.pricing import (
        PRICE_PER_DIAGNOSTIC_THB,
    )


def intake_and_decide(
    intake: IntakeResult,
    now: datetime | None = None,
) -> TenantDecision:
    """Pure function. Run decision_engine.decide() against the validated
    intake result. No DB, no LLM, no IO.

    Returns the TenantDecision. The caller (api layer, worker, report
    writer) is responsible for persisting the decision and emitting the
    appropriate audit event.
    """
    if now is None:
        now = datetime.now(tz=timezone.utc)
    cfg = default_reporting_config()
    orders = list(intake.orders)
    products = list(intake.products)
    return decide(orders=orders, products=products, cfg=cfg, now=now)


def price_thb_for_diagnostic() -> Decimal:
    """Single source of truth for the diagnostic price. Phase 4+ may
    add per-tier pricing."""
    return PRICE_PER_DIAGNOSTIC_THB


def fingerprint_intake(intake: IntakeResult) -> str:
    """Stable SHA-256 hex of the intake content. Used in report headers
    to prove the report was generated from this exact input (no silent
    drift between runs). Content-sensitive: same order_count with
    different order content produces a different fingerprint."""
    import json
    from core.sea.idempotency import compute_batch_checksum
    # Use the same canonicalization as the idempotency module so the
    # fingerprint is a true content hash, not a metadata hash.
    rows_payload: list[dict] = []
    for o in intake.orders:
        rows_payload.append(
            {
                "kind": "order",
                "idempotency_key": o.idempotency_key(),
            }
        )
    for p in intake.products:
        rows_payload.append(
            {
                "kind": "product",
                "idempotency_key": p.idempotency_key(),
            }
        )
    canonical = json.dumps(
        rows_payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return compute_batch_checksum(rows_payload)
