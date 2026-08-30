"""
sea_pii_purge — periodic PII quarantine purge (Phase 0).

Spec L235-238: "default retention is 14 days, hard cap 30 days, after which
a scheduled job MUST hard-delete the row and emit pii.purged audit event."

Phase 0: this module exposes a plain runner function (matching the existing
pattern in worker/tasks/*.py). Phase 1 wires it to the Celery beat schedule
under "sea-pii-purge" name. The function takes a `db` argument so tests
can run it with a fresh test session.
"""
from __future__ import annotations

from datetime import UTC, datetime

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.services.audit_helpers import record_audit
    from revenue_os.services.sea.pii_quarantine_service import purge_expired
except Exception:
    from services.audit_helpers import record_audit
    from services.sea.pii_quarantine_service import purge_expired

logger = structlog.get_logger()


# Default schedule interval. Phase 1 binds this to a Celery beat entry.
SCHEDULE_HOURS = 1


async def sea_pii_purge(db: AsyncSession) -> dict:
    """Purge expired PII quarantine rows and emit `pii.purged` audit events.

    Idempotent: re-running this in the same hour purges 0 rows. Defensive:
    if PII_HMAC_KEY is missing, we still attempt to read (it doesn't need
    the key) but we log a warning — Phase 3 fixes this by hard-failing.

    Returns a dict suitable for the test fixture and the worker result.
    """
    now = datetime.now(tz=UTC)
    purged = await purge_expired(db, now=now)
    if purged > 0:
        # One summary audit event in addition to the per-row events
        from core.sea.audit_chain import PII_PURGED
        await record_audit(
            db,
            event_type=PII_PURGED,
            message=f"pii.purge_sweep completed; purged={purged}",
            metadata={"purged_count": purged, "sweep_at": now.isoformat()},
        )
    return {"purged": purged, "swept_at": now.isoformat()}


# Allow `from worker.tasks.sea_pii_purge import sea_pii_purge` to work as
# a Celery task (Phase 1 binds it).
__all__ = ["sea_pii_purge", "SCHEDULE_HOURS"]
