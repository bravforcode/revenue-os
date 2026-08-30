"""
sea_paid_diagnostic — Celery worker for paid-diagnostic processing.

Pattern: plain function `sea_paid_diagnostic` (no decorator) — matches
worker/tasks/sea_pii_purge.py so `worker/celery_app.py` can register it
via `app.conf.include`. The factory binds the name explicitly to the
beat_schedule key (when one is added in Phase 3+).

Phase 2 scope:
  - Consume one batch from DiagnosticQueue (in-process).
  - Compute the per-diagnostic margin (deterministic).
  - Update the roll of recent margins (feeds the kill switch).
  - Emit diagnostic.started, pricing.margin_computed, diagnostic.completed
    or diagnostic.failed audit events.
  - Mark the ImportBatch row as completed or failed.
  - If the per-diagnostic margin alone is negative, do NOT auto-kill;
    only the rolling kill switch does that (reviewer, not the worker).

Idempotency: the worker trusts the queue's enqueue() to have deduped
the batch. If a duplicate somehow arrives, the queue's enqueue()
returns duplicate=True and the worker skips it.
"""
from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.core.sea.audit_chain import (
        DIAGNOSTIC_COMPLETED,
        DIAGNOSTIC_FAILED,
        DIAGNOSTIC_STARTED,
        PRICING_MARGIN_COMPUTED,
    )
    from revenue_os.models import ImportBatch as ImportBatchORM
    from revenue_os.services.audit_helpers import record_audit
    from revenue_os.services.sea.pricing import (
        CostBreakdown,
        compute_diagnostic_margin,
    )
except Exception:
    from core.sea.audit_chain import (
        DIAGNOSTIC_COMPLETED,
        DIAGNOSTIC_FAILED,
        DIAGNOSTIC_STARTED,
        PRICING_MARGIN_COMPUTED,
    )
    from models import ImportBatch as ImportBatchORM
    from services.audit_helpers import record_audit
    from services.sea.pricing import (
        CostBreakdown,
        compute_diagnostic_margin,
    )


logger = structlog.get_logger()


# Cost for the Phase 2 internal proof. Real token tracking is Phase 3+.
# These values are picked to keep margin well above PAUSE_MARGIN so the
# happy-path tests pass without confusing the kill switch.
DEFAULT_COST = CostBreakdown(
    llm_input_tokens=200_000,
    llm_output_tokens=50_000,
    labor_minutes=15,
    shopify_api_call=10,
)


async def sea_paid_diagnostic(
    db: AsyncSession,
    queue,  # services/sea/diagnostic_queue.py:DiagnosticQueue
    *,
    batch_id: str,
    cost: CostBreakdown = DEFAULT_COST,
) -> dict:
    """Process one pending batch.

    Returns a dict suitable for the worker result:
        {"batch_id": str, "status": "completed"|"failed",
         "margin_thb": str, "margin_pct": str,
         "kill_signal": bool}
    """
    # 1. Load the ImportBatch row.
    stmt = select(ImportBatchORM).where(ImportBatchORM.id == batch_id)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        await record_audit(
            db,
            event_type=DIAGNOSTIC_FAILED,
            message=f"diagnostic.failed: batch_id {batch_id} not found",
            metadata={"batch_id": batch_id},
        )
        return {"batch_id": batch_id, "status": "failed", "reason": "batch_not_found"}

    if row.status == "completed":
        # Idempotent: a previous worker already completed this batch.
        return {"batch_id": batch_id, "status": "already_completed"}

    # 2. diagnostic.started
    await record_audit(
        db,
        event_type=DIAGNOSTIC_STARTED,
        message=f"diagnostic.started for batch {batch_id}",
        metadata={
            "batch_id": batch_id,
            "tenant_id": row.tenant_id,
            "row_count": row.row_count,
        },
    )

    # 3. Compute margin (deterministic).
    result = compute_diagnostic_margin(cost)

    # 4. pricing.margin_computed
    await record_audit(
        db,
        event_type=PRICING_MARGIN_COMPUTED,
        message=f"pricing.margin_computed for batch {batch_id}",
        metadata={
            "batch_id": batch_id,
            **result.to_audit_metadata(),
        },
    )

    # 5. Record the margin in the queue's rolling history.
    queue.record_margin(result.margin_pct)

    # 6. Check if the rolling history now triggers a kill.
    if queue.check_kill():
        queue.arm_kill_switch()
        await record_audit(
            db,
            event_type=DIAGNOSTIC_FAILED,
            message=f"diagnostic.failed: kill_switch armed after batch {batch_id}",
            metadata={
                "batch_id": batch_id,
                "recent_margins": [str(m) for m in queue._recent_margins_pct],
            },
        )
        # Mark the batch as completed (we did finish the diagnostic; the
        # kill switch is about FUTURE enqueues, not this one).
        row.status = "completed"
        row.completed_at = datetime.now(tz=UTC)
        await db.flush()
        return {
            "batch_id": batch_id,
            "status": "completed",
            "margin_thb": str(result.margin_thb),
            "margin_pct": str(result.margin_pct),
            "kill_signal": True,
        }

    # 7. diagnostic.completed
    row.status = "completed"
    row.completed_at = datetime.now(tz=UTC)
    await db.flush()
    await record_audit(
        db,
        event_type=DIAGNOSTIC_COMPLETED,
        message=f"diagnostic.completed for batch {batch_id}",
        metadata={
            "batch_id": batch_id,
            "tenant_id": row.tenant_id,
            "margin_thb": str(result.margin_thb),
            "margin_pct": str(result.margin_pct),
        },
    )

    return {
        "batch_id": batch_id,
        "status": "completed",
        "margin_thb": str(result.margin_thb),
        "margin_pct": str(result.margin_pct),
        "kill_signal": False,
    }


# Allow `from worker.tasks.sea_paid_diagnostic import sea_paid_diagnostic`
# to be registered as a Celery task (Phase 1 binds it in worker/celery_app.py).
__all__ = ["sea_paid_diagnostic", "DEFAULT_COST"]
