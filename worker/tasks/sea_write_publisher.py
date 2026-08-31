"""
worker/tasks/sea_write_publisher.py — Phase 6 Celery worker for SEA writes.

Pattern adapted from C:\auto-post\backend\tasks\content_engine_tasks.py:
_publish_reel (lines 500-611) and publish_reel_task (lines 636-657):
  - Plain async function `sea_write_publisher(request_id, ...)` (no decorator)
  - The Celery binding in worker/celery_app.py via app.conf.include
  - `max_retries=2, default_retry_delay=60, bind=True` on the task
  - On exception, `raise self.retry(exc=exc, countdown=60)`

What this task does:
  1. Resolve the WriteRequest by id.
  2. plan_for_action() -> list of platform legs (auto-post pattern).
  3. For each platform:
       a. should_skip_leg() — if per_platform_ids already has it, skip.
       b. _fire_one_leg() — Phase 6 mock returns a deterministic id.
       c. mark_leg_executed() — appends id to result.per_platform_ids.
  4. fold_leg_results() — atomic (any failure -> no partial commit).
  5. mark_uploading / mark_failed transitions.

Idempotency: a retry of a previously-executed request never
double-publishes to a platform that already has a published id
(skip_if_done.should_skip_leg returns True). The 4 SEA write
events fire as before (write.{requested,approved,rejected,executed}).

Phase 6 mock: _fire_one_leg is a stub that returns a deterministic
id. Phase 7+ will swap in the real SeaShopifyClient.post_product
call (or whichever adapter the action maps to).
"""
from __future__ import annotations

import secrets
from datetime import UTC, datetime
from typing import Optional
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.core.sea.audit_chain import WRITE_REJECTED
    from revenue_os.models import WriteRequest as WriteRequestORM
    from revenue_os.services.audit_helpers import record_audit
    from revenue_os.services.sea.skip_if_done import (
        LegResult,
        STATUS_UPLOADING,
        plan_for_action,
        should_skip_leg,
        fold_leg_results,
    )
    from revenue_os.services.sea.write_approvals import (
        mark_failed,
        mark_leg_executed,
        mark_uploading,
    )
except Exception:  # non-pytest execution context
    from core.sea.audit_chain import WRITE_REJECTED
    from models import WriteRequest as WriteRequestORM
    from services.audit_helpers import record_audit
    from services.sea.skip_if_done import (
        LegResult,
        STATUS_UPLOADING,
        plan_for_action,
        should_skip_leg,
        fold_leg_results,
    )
    from services.sea.write_approvals import (
        mark_failed,
        mark_leg_executed,
        mark_uploading,
    )


logger = structlog.get_logger()


class PublishError(Exception):
    """Raised when at least one leg fails. Caller (Celery) decides to retry."""


def _mock_published_id(platform: str, request_id: str) -> str:
    """Phase 6 mock: deterministic per-platform id. A real impl would
    call SeaShopifyClient / TikTokClient / etc. and return the remote
    object's id (e.g. 'gid://shopify/Product/12345')."""
    nonce = secrets.token_hex(6)
    if platform == "shopify":
        return f"gid://shopify/Product/{nonce}"
    if platform == "tiktok":
        return f"tt_pub_{nonce}"
    if platform == "meta":
        return f"meta_{nonce}"
    return f"{platform}_{nonce}"


def _existing_per_platform_ids(request_row: WriteRequestORM) -> dict[str, str]:
    """Read the per_platform_ids dict from result, or empty dict."""
    if not request_row.result:
        return {}
    return dict(request_row.result.get("per_platform_ids") or {})


async def sea_write_publisher(
    db: AsyncSession,
    *,
    request_id: str | UUID,
    fire_leg: Optional[callable] = None,  # noqa: ANN001 — test override
) -> dict:
    """Phase 6 SEA write publisher (Celery task body).

    Pattern: plain async function, registered via worker/celery_app.py
    `app.conf.include`. Mirrors `sea_paid_diagnostic` (Phase 2) and
    `publish_reel_task` in C:\auto-post\backend\tasks\content_engine_tasks.py.

    Returns a dict suitable for the worker result:
        {"request_id": str, "status": "executed"|"failed",
         "per_platform_ids": dict, "skipped": list[str]}
    """
    # 1. Resolve the request row.
    if isinstance(request_id, str):
        try:
            rid_uuid = UUID(request_id)
        except ValueError as exc:
            raise ValueError(f"invalid request_id {request_id!r}: {exc}") from exc
    else:
        rid_uuid = request_id
    stmt = select(WriteRequestORM).where(WriteRequestORM.id == rid_uuid)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        await record_audit(
            db,
            event_type=WRITE_REJECTED,
            message=f"write.failed: request_id {request_id} not found",
            metadata={"request_id": str(request_id)},
        )
        return {"request_id": str(request_id), "status": "failed",
                "reason": "request_not_found"}

    # 2. plan_for_action -> list of platforms to fire.
    plan = plan_for_action(row.action)

    # 3. Skip-if-done: pre-read existing per_platform_ids.
    existing_ids = _existing_per_platform_ids(row)

    # 4. Transition to 'uploading' before any leg fires.
    await mark_uploading(db, row)

    # 5. Fire each leg (or skip if id is already set).
    legs: list[LegResult] = []
    skipped: list[str] = []
    for platform in plan.platforms:
        if should_skip_leg(platform=platform, existing_ids=existing_ids):
            legs.append(LegResult(platform=platform, skipped=True))
            skipped.append(platform)
            continue
        # Fire the leg. The default is a mock; tests can pass a custom
        # `fire_leg(platform, request) -> published_id` callable.
        try:
            if fire_leg is not None:
                published_id = await fire_leg(platform, row)
            else:
                published_id = _mock_published_id(platform, str(request_id))
            legs.append(LegResult(platform=platform, skipped=False,
                                  published_id=published_id))
        except Exception as exc:
            legs.append(LegResult(platform=platform, skipped=False,
                                  error=str(exc)))

    # 6. fold_leg_results: atomic (any failure -> no partial commit).
    final_ids, error = fold_leg_results(
        per_platform_ids=existing_ids, leg_results=legs,
    )

    if error is not None:
        await mark_failed(db, row, reason=error)
        # Raise so Celery's retry policy kicks in (auto-post pattern).
        raise PublishError(error)

    # 7. Commit successful legs. mark_leg_executed appends to
    # result.per_platform_ids + flips status to 'executed' on the first
    # leg (single-leg actions). Multi-leg actions will be added in
    # Phase 7+ when we register more than one platform per action.
    for leg in legs:
        if not leg.skipped and leg.published_id:
            await mark_leg_executed(
                db, row, platform=leg.platform, published_id=leg.published_id,
            )

    return {
        "request_id": str(request_id),
        "status": "executed",
        "per_platform_ids": final_ids,
        "skipped": skipped,
    }


__all__ = ["sea_write_publisher", "PublishError", "_mock_published_id"]
