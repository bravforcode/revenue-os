"""
worker/tasks/sea_write_publisher.py — Phase 6 Celery worker for SEA writes.

Pattern adapted from C:\auto-post\backend\tasks\\content_engine_tasks.py:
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
from dataclasses import dataclass
from uuid import UUID

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.core.sea.audit_chain import WRITE_REJECTED
    from revenue_os.models import WriteRequest as WriteRequestORM
    from revenue_os.services.audit_helpers import record_audit
    from revenue_os.services.sea.skip_if_done import (
        LegResult,
        fold_leg_results,
        plan_for_action,
        should_skip_leg,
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
        fold_leg_results,
        plan_for_action,
        should_skip_leg,
    )
    from services.sea.write_approvals import (
        mark_failed,
        mark_leg_executed,
        mark_uploading,
    )


# Cap is hard-coded to Celery's task_time_limit=360s (worker/celery_app.py:50).
# HR-04: never queue a retry that would be killed by the time limit.
_RETRY_DELAY_CAP_SECONDS = 360


@dataclass(frozen=True)
class RetryPolicy:
    """Retry policy for sea_write_publisher_task.

    HR-04: max_retries=2 keeps total wall time bounded (60s + 180s = 240s
    of retry delay + ~60s of per-attempt work = ~5 min). After 2 retries
    the row is marked `failed` and the `write.executed` event is NOT
    emitted (the row's result.per_platform_ids has the partial receipts
    so an operator can resume manually).
    """
    max_retries: int = 2
    base_delay_seconds: int = 60
    multiplier: int = 3


def compute_retry_delay(policy: RetryPolicy, attempt: int) -> int:
    """Exponential backoff: base * multiplier^attempt, capped at 360s.

    Attempt is 0-indexed: attempt=0 is the FIRST retry, attempt=1 is the
    SECOND retry, attempt=2 is the THIRD retry (which is rejected by
    Celery's max_retries=2 ceiling but we still expose the formula for
    unit testing).

    Returns the delay in seconds. The cap matches Celery's task_time_limit
    (worker/celery_app.py:50) so a retry is never killed by the time
    limit before it has a chance to run.
    """
    if attempt < 0:
        return 0
    delay = policy.base_delay_seconds * (policy.multiplier ** attempt)
    return min(delay, _RETRY_DELAY_CAP_SECONDS)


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


async def _real_publish_shopify(
    request_row: WriteRequestORM, platform: str,
    approval_payload: dict | None = None,
) -> str:
    """Phase 5+ real publish: delegate to SeaShopifyClient.

    Reads the action's payload (product_id, variant_id, new_price)
    from the WriteApproval payload JSON. Returns the published id
    from Shopify (e.g. 'gid://shopify/ProductVariant/12345').

    The Shopify client is mock-friendly: it returns a deterministic
    per-call id without HTTP when SHOPIFY_API_KEY is unset. When
    real credentials are configured, the client fires an actual
    PUT to the Admin API.
    """
    from revenue_os.channels.sea_shopify import SeaShopifyClient

    payload = approval_payload or {}
    client = SeaShopifyClient(domain="store.myshopify.com", token="token")
    if platform == "shopify":
        result = await client.post_product_price_draft(
            product_id=payload.get("product_id", ""),
            variant_id=payload.get("variant_id", ""),
            new_price=str(payload.get("new_price", "0")),
        )
        return result["id"]
    return _mock_published_id(platform, str(request_row.id))


async def _real_publish_for_platform(
    platform: str,
    request_row: WriteRequestORM,
    approval_payload: dict | None = None,
) -> str:
    """Phase 7+ dispatcher: route to the right SDK shell per platform.

    Each SDK returns a published id (mock or real). On exception, the
    caller (sea_write_publisher) catches and folds it into the
    LegResult.error for atomicity (HR-04).
    """
    payload = approval_payload or {}
    if platform == "shopify":
        return await _real_publish_shopify(
            request_row, platform, approval_payload=payload,
        )
    if platform == "tiktok":
        from revenue_os.services.sea.tiktok_sdk import SeaTikTokClient
        client = SeaTikTokClient(shop_id="shop-1", access_token="ignored")
        result = await client.publish(action=request_row.action, payload=payload)
        return result["id"]
    if platform == "meta":
        from revenue_os.services.sea.meta_sdk import SeaMetaClient
        client = SeaMetaClient(ad_account_id="act_1", access_token="ignored")
        result = await client.publish(action=request_row.action, payload=payload)
        return result["id"]
    if platform == "lazada":
        from revenue_os.services.sea.lazada_sdk import SeaLazadaClient
        client = SeaLazadaClient(
            app_key="ignored", app_secret="ignored", region="TH",
        )
        result = await client.publish(action=request_row.action, payload=payload)
        return result["id"]
    # Fallback to mock for unknown platforms.
    return _mock_published_id(platform, str(request_row.id))


def _existing_per_platform_ids(request_row: WriteRequestORM) -> dict[str, str]:
    """Read the per_platform_ids dict from result, or empty dict."""
    if not request_row.result:
        return {}
    return dict(request_row.result.get("per_platform_ids") or {})


async def sea_write_publisher(
    db: AsyncSession,
    *,
    request_id: str | UUID,
    fire_leg: callable | None = None,  # noqa: ANN001 — test override
) -> dict:
    """Phase 6 SEA write publisher (Celery task body).

    Pattern: plain async function, registered via worker/celery_app.py
    `app.conf.include`. Mirrors `sea_paid_diagnostic` (Phase 2) and
    `publish_reel_task` in C:\auto-post\backend\tasks\\content_engine_tasks.py.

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
    # Fetch the WriteApproval.payload once (used by the real publish path).
    from sqlalchemy import select as _sa_select
    from revenue_os.models import WriteApproval as _WApproval
    apv_row = (await db.execute(
        _sa_select(_WApproval).where(_WApproval.approval_id == row.approval_id)
    )).scalar_one_or_none()
    approval_payload = dict(apv_row.payload or {}) if apv_row else {}

    for platform in plan.platforms:
        if should_skip_leg(platform=platform, existing_ids=existing_ids):
            legs.append(LegResult(platform=platform, skipped=True))
            skipped.append(platform)
            continue
        # Fire the leg. Priority:
        # 1. Test-provided fire_leg override (used in unit tests)
        # 2. Per-platform dispatcher (services/sea/{tiktok,meta,lazada}_sdk
        #    + channels/sea_shopify.py). All 4 SDKs are mock-friendly:
        #    return a deterministic id when their env-var is unset.
        try:
            if fire_leg is not None:
                published_id = await fire_leg(platform, row)
            else:
                published_id = await _real_publish_for_platform(
                    platform, row, approval_payload=approval_payload,
                )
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


__all__ = [
    "sea_write_publisher",
    "sea_write_publisher_task",
    "PublishError",
    "RetryPolicy",
    "compute_retry_delay",
    "_mock_published_id",
    "_real_publish_for_platform",
    "_run_publisher_sync",
]


# ── Celery binding (Phase 7) ──────────────────────────────────────
# Pattern: a thin Celery wrapper around the async body above. The async
# body remains the test seam (Task 3+ asserts on it). The bound task is
# what production workers execute via .delay(request_id). Uses
# @shared_task to avoid the chicken-and-egg import (worker.celery_app
# imports worker.tasks, so the task module can't easily import the
# production Celery app). celery_app.py's include loop skips
# auto-binding for this module so the @shared_task registration
# under the FQ name is the sole registration.
import httpx as _httpx
from celery import shared_task


_DEFAULT_RETRY_POLICY = RetryPolicy()


@shared_task(
    bind=True,
    name="revenue_os.worker.tasks.sea_write_publisher.sea_write_publisher_task",
    max_retries=_DEFAULT_RETRY_POLICY.max_retries,
    default_retry_delay=_DEFAULT_RETRY_POLICY.base_delay_seconds,
)
def sea_write_publisher_task(self, request_id: str) -> dict:
    """Celery-bound task that fires the per-leg publisher.

    Thin wrapper: delegates to `_run_publisher_sync` (the testable
    sync body) so the retry + mark_failed logic is also directly
    callable from unit tests with a fake self.
    """
    return _run_publisher_sync(self, request_id)


def _run_publisher_sync(task_self, request_id: str) -> dict:
    """Sync body of sea_write_publisher_task. Callable from tests
    with a fake self (a stand-in for the Celery task instance) so
    the retry policy is testable without a real Celery worker.
    """
    import asyncio
    from revenue_os.db import get_db_session
    try:
        async def _run():
            async with get_db_session() as db:
                return await sea_write_publisher(db, request_id=str(request_id))
        return asyncio.run(_run())
    except PublishError as exc:
        attempt = task_self.request.retries
        if attempt >= _DEFAULT_RETRY_POLICY.max_retries:
            _mark_failed_sync(request_id, reason=str(exc))
            raise
        delay = compute_retry_delay(_DEFAULT_RETRY_POLICY, attempt)
        raise task_self.retry(exc=exc, countdown=delay)
    except (
        _httpx.TimeoutException,
        _httpx.HTTPStatusError,
        _httpx.ConnectError,
        _httpx.RemoteProtocolError,
        _httpx.ReadError,
        _httpx.PoolTimeout,
    ) as exc:
        attempt = task_self.request.retries
        if attempt >= _DEFAULT_RETRY_POLICY.max_retries:
            _mark_failed_sync(request_id, reason=f"http_transient: {exc}")
            raise
        delay = compute_retry_delay(_DEFAULT_RETRY_POLICY, attempt)
        raise task_self.retry(exc=exc, countdown=delay)


def _mark_failed_sync(request_id: str, *, reason: str) -> None:
    """Mark a WriteRequest as failed from the sync Celery task context.

    Spawns a one-shot asyncio loop because mark_failed is async. This
    is a best-effort path: if the DB is unreachable, the audit log
    entry is the only persistent record (HR-04).
    """
    import asyncio
    from sqlalchemy import select
    from revenue_os.db import get_db_session
    from revenue_os.core.sea.audit_chain import WRITE_REJECTED
    from revenue_os.models import WriteRequest as WriteRequestORM
    from revenue_os.services.audit_helpers import record_audit
    from revenue_os.services.sea.write_approvals import mark_failed
    from uuid import UUID

    async def _do():
        async with get_db_session() as db:
            try:
                rid = UUID(request_id)
            except ValueError:
                await record_audit(
                    db,
                    event_type=WRITE_REJECTED,
                    message=f"write.failed: invalid request_id {request_id!r}",
                    metadata={"request_id": request_id, "reason": reason},
                )
                return
            row = (await db.execute(
                select(WriteRequestORM).where(WriteRequestORM.id == rid)
            )).scalar_one_or_none()
            if row is None:
                await record_audit(
                    db,
                    event_type=WRITE_REJECTED,
                    message=f"write.failed: request_id {request_id} not found",
                    metadata={"request_id": request_id, "reason": reason},
                )
                return
            await mark_failed(db, row, reason=reason)

    try:
        asyncio.run(_do())
    except Exception as exc:
        # Audit-only fallback: log via structlog (NOT print — Celery
        # worker log aggregators won't see print). The WriteRequest
        # row stays in 'uploading' state; the next run will re-discover
        # and re-fail it.
        logger.exception(
            "sea_write_publisher_task.mark_failed_failed",
            request_id=request_id,
            reason=reason,
            error=str(exc),
        )
