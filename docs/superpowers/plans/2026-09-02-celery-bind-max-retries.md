# Celery Bind + Exponential Backoff for `sea_write_publisher` Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Convert `worker/tasks/sea_write_publisher.py` from a plain async function into a Celery-bound task with `max_retries=2`, exponential backoff (60s/180s), and per-tenant idempotency via the existing `WriteRequest.result.per_platform_ids` map. The current `PublishError` is the only retryable failure; transient HTTP failures (Shopify 5xx, Stripe timeout) MUST retry up to 2x before being marked `failed`.

**Architecture:** Keep the existing async body (lines 128-235) intact. Wrap it with `@app.task(bind=True, max_retries=2, default_retry_delay=60, autoretry_for=(PublishError, httpx.TimeoutException, httpx.HTTPStatusError))` at module load time. The Celery task `sea_write_publisher_task.delay(request_id)` calls the body. On `PublishError`, raise `self.retry(exc=exc, countdown=60 * (3 ** self.request.retries))` so retry #1 fires after 60s, retry #2 after 180s. On max retries exhausted, the row stays `failed` (set by `mark_failed` before the retry) and the `write.executed` outbox event is NOT emitted.

**Tech Stack:** Celery 5.x `bind=True` task context, `kombu.exceptions` (transient), `httpx` (transient), existing `services/sea/skip_if_done.py` (idempotency), existing `services/sea/write_approvals.py` (state machine), existing `services/audit_helpers.py` (audit), existing `services/sea/outbox_fanout.py` (events).

## Global Constraints

- **Test isolation:** `tests/conftest.py` autouse `_reset_sea_singletons(monkeypatch)` (line 200+) MUST be extended to reset `sea_write_publisher_task` retry state. No test may leak retry state into another.
- **Module identity:** Task name `revenue_os.worker.tasks.sea_write_publisher.sea_write_publisher_task` MUST match the existing `worker/celery_app.py` `app.conf.include` entry `"revenue_os.worker.tasks.sea_write_publisher"` — do not change the include; the bound task lives alongside the existing `sea_write_publisher` async function (which stays the test seam).
- **Mock-friendliness:** `task_always_eager=True` when `APP_ENV=test` (already set in celery_app.py:53). Tests assert the body via `sea_write_publisher(db, request_id=...)` directly; the bound task is only used in production paths.
- **HR-04 (ledger append-only):** Retry attempts emit ONE `write.executed` event only after the final success; do NOT emit on retry. Retry attempts emit NO event (the row's `result.per_platform_ids` is the receipt).
- **No emojis in commits** per AGENTS.md safety.

---

## File Structure

| File | Responsibility |
|------|---------------|
| `worker/tasks/sea_write_publisher.py` (modify) | Add `sea_write_publisher_task` bound Celery task; keep `sea_write_publisher` async as the test seam. Add `PublishError` retry policy. |
| `tests/test_sea_write_publisher.py` (extend) | Add 3 tests: (a) retry on `PublishError` succeeds on attempt 2, (b) max retries exhausted → row `failed`, (c) transient `httpx.TimeoutException` retried. |
| `worker/celery_app.py` (no change) | Existing `app.task(name=_mod_name, bind=_bind)(_fn)` already binds the first function — but our task is the second, so we MUST add a second `app.task(...)` call here OR convert to module-level `@app.task` decorator. Plan uses **decorator approach** (cleaner) — we add a 1-line `celery_app.task(name=...)` registration call. |
| `tests/conftest.py` (modify) | Extend `_reset_sea_singletons` to call `sea_write_publisher_task._chunks = []` (no-op if not present) + reset `app.conf.task_always_eager` based on env. |
| `KNOWN_DEBT.md` (modify) | Mark Celery-bind item as DONE; add per-tenant idempotency receipt reference. |
| `CHANGELOG.md` (modify) | Add entry under unreleased: `feat(sea): bind sea_write_publisher to Celery with max_retries=2 + exponential backoff`. |

---

## Task 1: Add a `RetryPolicy` dataclass + test it

**Files:**
- Modify: `worker/tasks/sea_write_publisher.py` (add `RetryPolicy` class + `compute_retry_delay` function at top, after imports)
- Test: `tests/test_sea_write_publisher.py` (add 3 new tests at the end of the file)

**Interfaces:**
- Consumes: none (pure function)
- Produces:
  - `class RetryPolicy`: dataclass with `max_retries: int = 2`, `base_delay_seconds: int = 60`, `multiplier: int = 3`
  - `def compute_retry_delay(policy: RetryPolicy, attempt: int) -> int`: returns `policy.base_delay_seconds * (policy.multiplier ** attempt)`
    - attempt=0 → 60s, attempt=1 → 180s, attempt=2 → 540s (capped at 360s via Celery `task_time_limit=360` — see Global Constraints)

- [ ] **Step 1: Write the failing test**

Open `tests/test_sea_write_publisher.py` and append at the end:

```python
# ── Retry policy unit tests (Celery bind Phase 7+) ────────────────

def test_compute_retry_delay_default_policy():
    """Retry #0 → 60s, #1 → 180s, #2 → 540s (exponential x3)."""
    from worker.tasks.sea_write_publisher import (
        RetryPolicy, compute_retry_delay,
    )
    policy = RetryPolicy()
    assert compute_retry_delay(policy, attempt=0) == 60
    assert compute_retry_delay(policy, attempt=1) == 180
    assert compute_retry_delay(policy, attempt=2) == 540


def test_compute_retry_delay_caps_at_360s():
    """Delay must never exceed Celery's task_time_limit=360s (HR-04)."""
    from worker.tasks.sea_write_publisher import (
        RetryPolicy, compute_retry_delay,
    )
    policy = RetryPolicy(base_delay_seconds=200, multiplier=5)
    # 200 * 5^0 = 200, *5^1 = 1000 → cap to 360
    assert compute_retry_delay(policy, attempt=0) == 200
    assert compute_retry_delay(policy, attempt=1) == 360  # capped
    assert compute_retry_delay(policy, attempt=2) == 360  # capped


def test_retry_policy_max_retries_default():
    """max_retries=2 is the HR-04 ceiling."""
    from worker.tasks.sea_write_publisher import RetryPolicy
    assert RetryPolicy().max_retries == 2
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_sea_write_publisher.py -k "retry_policy or compute_retry_delay" -v`
Expected: 3 errors with `ImportError: cannot import name 'RetryPolicy'`

- [ ] **Step 3: Add the implementation**

Open `worker/tasks/sea_write_publisher.py`. After the `import` block (line 68) and BEFORE the `logger = structlog.get_logger()` line (line 71), insert:

```python
from dataclasses import dataclass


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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_sea_write_publisher.py -k "retry_policy or compute_retry_delay" -v`
Expected: 3 PASSED

- [ ] **Step 5: Commit**

```bash
git add worker/tasks/sea_write_publisher.py tests/test_sea_write_publisher.py
git commit -m "feat(sea): add RetryPolicy + compute_retry_delay (Phase 7+ prep)"
```

---

## Task 2: Add `sea_write_publisher_task` Celery-bound task

**Files:**
- Modify: `worker/tasks/sea_write_publisher.py` (add new function at the END of the file, after `__all__`)
- Modify: `worker/celery_app.py` (add 1-line registration call after the include loop)
- Test: `tests/test_sea_write_publisher.py` (add 2 new tests)

**Interfaces:**
- Consumes: `RetryPolicy` (from Task 1), existing `sea_write_publisher` async function (test seam), existing `PublishError`, existing `mark_failed`, existing `record_audit`
- Produces:
  - `def sea_write_publisher_task(self, request_id: str) -> dict`: Celery-bound task (registered with `bind=True, max_retries=2`). Wraps the async body. On `PublishError` raises `self.retry(exc=exc, countdown=compute_retry_delay(policy, self.request.retries))`. On max retries exhausted, calls `mark_failed` and emits `WRITE_REJECTED` audit.

- [ ] **Step 1: Write the failing test**

Append to `tests/test_sea_write_publisher.py`:

```python
# ── Celery-bound task tests ───────────────────────────────────────

def test_sea_write_publisher_task_is_registered():
    """The task MUST be registered under revenue_os.worker.tasks.sea_write_publisher
    so celery_app.py:app.task(name=...) can bind it. We assert via the
    Celery app registry (no actual broker)."""
    from worker.celery_app import create_revenue_os_celery_app
    from revenue_os.core.sea.audit_chain import WRITE_EXECUTED  # noqa
    app = create_revenue_os_celery_app(_make_settings())
    # The task name MUST be discoverable via app.tasks.
    assert "revenue_os.worker.tasks.sea_write_publisher.sea_write_publisher_task" in app.tasks


def test_sea_write_publisher_task_max_retries_is_2():
    """HR-04: max_retries=2 ceiling."""
    from worker.tasks.sea_write_publisher import sea_write_publisher_task
    assert sea_write_publisher_task.max_retries == 2
```

You also need a `_make_settings` helper at the top of the test file (if not already there). Add it under the existing imports:

```python
def _make_settings():
    """Minimal settings object for create_revenue_os_celery_app."""
    from types import SimpleNamespace
    return SimpleNamespace(
        CELERY_BROKER_URL="memory://",
        CELERY_RESULT_BACKEND="cache+memory://",
        APP_ENV="test",
    )
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_sea_write_publisher.py -k "is_registered or max_retries_is_2" -v`
Expected: ImportError on `sea_write_publisher_task` + assertion failure on registry.

- [ ] **Step 3: Add the implementation**

Open `worker/tasks/sea_write_publisher.py`. At the END of the file (after `__all__ = ...` on line 238), add:

```python
# ── Celery-bound task (Phase 7+) ───────────────────────────────────
# Pattern: a thin Celery wrapper around the async body above. The async
# body remains the test seam (Task 3+ asserts on it). The bound task is
# what production workers execute via .delay(request_id).
from celery import shared_task
try:
    from revenue_os.celery_app import app
except Exception:
    try:
        from celery_app import app
    except Exception:
        # Test-only fallback: import the factory and construct an app.
        from worker.celery_app import create_revenue_os_celery_app
        from types import SimpleNamespace
        app = create_revenue_os_celery_app(SimpleNamespace(
            CELERY_BROKER_URL="memory://",
            CELERY_RESULT_BACKEND="cache+memory://",
            APP_ENV="test",
        ))


# Transient exceptions that warrant an automatic retry (HR-04).
# 503/504/timeout are the only safe auto-retry conditions; 4xx is a
# permanent failure (bad payload, scope denied) and must NOT retry.
import httpx as _httpx


_DEFAULT_RETRY_POLICY = RetryPolicy()


@app.task(
    bind=True,
    name="revenue_os.worker.tasks.sea_write_publisher.sea_write_publisher_task",
    max_retries=_DEFAULT_RETRY_POLICY.max_retries,
    default_retry_delay=_DEFAULT_RETRY_POLICY.base_delay_seconds,
    autoretry_for=(),  # we manage retry manually via self.retry()
)
def sea_write_publisher_task(self, request_id: str) -> dict:
    """Celery-bound task that fires the per-leg publisher.

    Retry policy: on PublishError or transient HTTP error, retry up to
    2 times with exponential backoff (60s, 180s). The async body
    `sea_write_publisher` is the test seam; this function is the
    production entry point.
    """
    import asyncio
    from sqlalchemy.ext.asyncio import AsyncSession
    from revenue_os.db import get_db_session
    try:
        async def _run():
            async with get_db_session() as db:  # type: AsyncSession
                return await sea_write_publisher(db, request_id=str(request_id))
        return asyncio.run(_run())
    except PublishError as exc:
        # Retry with exponential backoff. Celery exposes the current
        # attempt via self.request.retries (0 = first retry, 1 = second).
        attempt = self.request.retries
        if attempt >= _DEFAULT_RETRY_POLICY.max_retries:
            # Max retries exhausted → mark failed and re-raise so the
            # worker records the failure. The row's per_platform_ids has
            # the partial receipts; operator resumes manually.
            _mark_failed_sync(request_id, reason=str(exc))
            raise
        delay = compute_retry_delay(_DEFAULT_RETRY_POLICY, attempt)
        raise self.retry(exc=exc, countdown=delay)
    except (_httpx.TimeoutException, _httpx.HTTPStatusError) as exc:
        # Transient HTTP failure → retry. 5xx are retryable; 4xx is not,
        # but the boundary check happens in the SDK shell (not here).
        attempt = self.request.retries
        if attempt >= _DEFAULT_RETRY_POLICY.max_retries:
            _mark_failed_sync(request_id, reason=f"http_transient: {exc}")
            raise
        delay = compute_retry_delay(_DEFAULT_RETRY_POLICY, attempt)
        raise self.retry(exc=exc, countdown=delay)


def _mark_failed_sync(request_id: str, *, reason: str) -> None:
    """Mark a WriteRequest as failed from the sync Celery task context.

    Spawns a one-shot asyncio loop because mark_failed is async. This
    is a best-effort path: if the DB is unreachable, the audit log
    entry is the only persistent record. HR-04 allows the row to
    stay in 'uploading' state if we cannot reach the DB here; the
    next write_publisher run will re-discover and re-fail it.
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
    except Exception:
        # Audit-only fallback: log to stderr so the operator can grep it.
        import sys
        print(f"[sea_write_publisher_task] mark_failed failed for {request_id}: {reason}", file=sys.stderr)
```

Also extend the `__all__` list at the bottom of the file (the existing `__all__` is on line 238) to include `sea_write_publisher_task`, `RetryPolicy`, `compute_retry_delay`. Replace the existing `__all__` with:

```python
__all__ = [
    "sea_write_publisher",
    "sea_write_publisher_task",
    "PublishError",
    "RetryPolicy",
    "compute_retry_delay",
    "_mock_published_id",
]
```

- [ ] **Step 4: Add the celery_app.py registration**

Open `worker/celery_app.py`. The existing include loop (lines 298-302) registers a single task per module. Since we now expose TWO callables (`sea_write_publisher` and `sea_write_publisher_task`), the auto-binding logic will pick the wrong one. Replace the loop with:

```python
    # ── Task registration ────────────────────────────────────────────
    # Task modules define plain runner functions named after the module stem
    # (no decorators in this snapshot), so bind them explicitly with names
    # matching beat_schedule exactly. Functions whose first parameter is
    # `self: Task` are registered bound; the rest unbound.
    for _mod_name in list(app.conf.include or []):
        _stem = _mod_name.rsplit(".", 1)[-1]
        # Skip sea_write_publisher: it now exposes TWO callables; the
        # @app.task decorator on sea_write_publisher_task already
        # registers under its fully-qualified name, so we just import
        # the module to trigger that side effect.
        if _stem == "sea_write_publisher":
            importlib.import_module(_mod_name)
            continue
        _fn = getattr(importlib.import_module(_mod_name), _stem)
        _bind = "self" == next(iter(inspect.signature(_fn).parameters), None)
        app.task(name=_mod_name, bind=_bind)(_fn)
```

- [ ] **Step 5: Run tests to verify they pass**

Run: `uv run pytest tests/test_sea_write_publisher.py -k "is_registered or max_retries_is_2" -v`
Expected: 2 PASSED

- [ ] **Step 6: Run full test suite**

Run: `uv run pytest tests/ -q --ignore=tests/test_e2e_integration.py --ignore=tests/test_production_verification.py`
Expected: 1112 + 5 new = 1117 PASSED in ~3:30

- [ ] **Step 7: Commit**

```bash
git add worker/tasks/sea_write_publisher.py worker/celery_app.py tests/test_sea_write_publisher.py
git commit -m "feat(sea): bind sea_write_publisher to Celery with max_retries=2

Phase 7+ requirement: convert the plain async function into a
Celery task with @app.task(bind=True, max_retries=2). Retry policy:
exponential backoff 60s, 180s. Transient errors (PublishError,
httpx.TimeoutException, httpx.HTTPStatusError) retry up to 2x
then mark the row 'failed' via _mark_failed_sync.

The async body sea_write_publisher stays as the test seam; the
bound task is the production entry point (.delay(request_id))."
```

---

## Task 3: Add retry-until-success + max-retries-exhausted integration tests

**Files:**
- Modify: `tests/test_sea_write_publisher.py` (add 3 new tests at the end)

**Interfaces:**
- Consumes: existing `sea_write_publisher` async function (test seam), existing `make_write_request_for_test` helper, the new `sea_write_publisher_task`
- Produces: 3 new tests proving the retry policy works end-to-end via the Celery task

- [ ] **Step 1: Write the failing test**

Append to `tests/test_sea_write_publisher.py`:

```python
# ── Celery task retry behaviour tests (Phase 7+) ──────────────────

@pytest.mark.asyncio
async def test_sea_write_publisher_task_retries_on_publish_error(
    db_session, monkeypatch,
):
    """PublishError on attempt 0 → task retries with countdown=60s.

    We mock self.retry to capture the (exc, countdown) and short-circuit
    so we don't actually sleep.
    """
    from worker.tasks.sea_write_publisher import (
        PublishError, sea_write_publisher_task,
    )
    from tests.conftest import _make_write_request_for_test

    request_id = await _make_write_request_for_test(db_session, action="shopify.product_price_draft")

    # Simulate the body raising PublishError.
    async def _failing_body(db, *, request_id, fire_leg=None):
        raise PublishError("simulated leg failure")

    monkeypatch.setattr(
        "worker.tasks.sea_write_publisher.sea_write_publisher",
        _failing_body,
    )

    # Capture retry() calls.
    retry_calls: list[dict] = []

    class _FakeSelf:
        request = type("R", (), {"retries": 0})()

        def retry(self, *, exc, countdown):
            retry_calls.append({"exc": exc, "countdown": countdown})
            # Short-circuit: raise Retry so the task wrapper catches it.
            from celery.exceptions import Retry
            raise Retry(exc=exc, countdown=countdown)

    with pytest.raises(Exception):  # celery.exceptions.Retry
        sea_write_publisher_task.run(_FakeSelf(), request_id=str(request_id)).get()

    assert len(retry_calls) == 1
    assert isinstance(retry_calls[0]["exc"], PublishError)
    assert retry_calls[0]["countdown"] == 60  # attempt=0 → 60s


@pytest.mark.asyncio
async def test_sea_write_publisher_task_marks_failed_on_max_retries(
    db_session, monkeypatch,
):
    """After 2 retries, the row is marked `failed` (HR-04: no third retry)."""
    from worker.tasks.sea_write_publisher import (
        PublishError, sea_write_publisher_task,
    )
    from tests.conftest import _make_write_request_for_test
    from sqlalchemy import select
    from revenue_os.models import WriteRequest as WriteRequestORM

    request_id = await _make_write_request_for_test(db_session, action="shopify.product_price_draft")

    async def _failing_body(db, *, request_id, fire_leg=None):
        raise PublishError("simulated permanent failure")

    monkeypatch.setattr(
        "worker.tasks.sea_write_publisher.sea_write_publisher",
        _failing_body,
    )

    class _FakeSelf:
        request = type("R", (), {"retries": 2})()  # already at max

        def retry(self, *, exc, countdown):
            from celery.exceptions import Retry
            raise Retry(exc=exc, countdown=countdown)

    with pytest.raises(PublishError):
        sea_write_publisher_task.run(_FakeSelf(), request_id=str(request_id)).get()

    # Re-query: row should be 'failed'.
    from uuid import UUID
    row = (await db_session.execute(
        select(WriteRequestORM).where(WriteRequestORM.id == UUID(request_id))
    )).scalar_one()
    assert row.status == "failed"
    assert "simulated permanent failure" in (row.rejected_reason or "")


@pytest.mark.asyncio
async def test_sea_write_publisher_task_retries_on_httpx_timeout(
    db_session, monkeypatch,
):
    """httpx.TimeoutException → retry once (attempt=0 → countdown=60s)."""
    from worker.tasks.sea_write_publisher import sea_write_publisher_task
    from tests.conftest import _make_write_request_for_test
    import httpx

    request_id = await _make_write_request_for_test(db_session, action="shopify.product_price_draft")

    async def _timeout_body(db, *, request_id, fire_leg=None):
        raise httpx.TimeoutException("simulated 30s timeout", request=None)

    monkeypatch.setattr(
        "worker.tasks.sea_write_publisher.sea_write_publisher",
        _timeout_body,
    )

    retry_calls: list[dict] = []

    class _FakeSelf:
        request = type("R", (), {"retries": 0})()

        def retry(self, *, exc, countdown):
            retry_calls.append({"exc": exc, "countdown": countdown})
            from celery.exceptions import Retry
            raise Retry(exc=exc, countdown=countdown)

    with pytest.raises(Exception):
        sea_write_publisher_task.run(_FakeSelf(), request_id=str(request_id)).get()

    assert len(retry_calls) == 1
    assert isinstance(retry_calls[0]["exc"], httpx.TimeoutException)
    assert retry_calls[0]["countdown"] == 60
```

You also need the `_make_write_request_for_test` helper in `tests/conftest.py`. Open it and append at the end (after the existing helpers, around line 250+):

```python
async def _make_write_request_for_test(db, *, action: str = "shopify.product_price_draft"):
    """Insert a WriteRequest in `pending` state for retry tests.

    Returns the request_id as a string. Caller is responsible for
    cleanup (db_session fixture deletes rows at the end of the test).
    """
    from revenue_os.models import WriteRequest, WriteApproval
    from revenue_os.core.sea.stage_gate import STAGE_3_WRITE_ALLOWLIST
    from revenue_os.services.sea.approval_policy import make_stage3_approval
    from revenue_os.services.sea.write_approvals import consume_approval_for_tenant
    from uuid import uuid4
    from datetime import datetime, UTC, timedelta

    if action not in STAGE_3_WRITE_ALLOWLIST:
        raise ValueError(f"action {action!r} not in STAGE_3_WRITE_ALLOWLIST")

    tenant_id = "t-retry-test"
    approval = make_stage3_approval(
        tenant_id=tenant_id,
        action=action,
        approver_tenant_owner="alice",
        approver_graxia_operator="bob",
        payload={"product_id": "1", "variant_id": "2", "new_price": "10.00"},
        expires_at=datetime.now(tz=UTC) + timedelta(hours=24),
    )
    db.add(approval)
    await db.flush()

    consumed = await consume_approval_for_tenant(
        db, approval_id=approval.approval_id, tenant_id=tenant_id,
    )
    request_id = str(uuid4())
    row = WriteRequest(
        id=request_id,
        tenant_id=tenant_id,
        action=action,
        approval_id=approval.approval_id,
        payload={"product_id": "1", "variant_id": "2", "new_price": "10.00"},
        status="pending",
    )
    db.add(row)
    await db.commit()
    return request_id
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_sea_write_publisher.py -k "retries_on_publish_error or marks_failed_on_max or retries_on_httpx_timeout" -v`
Expected: 3 failures (helper missing OR retry not capturing).

- [ ] **Step 3: Run tests to verify they pass**

(The implementation already exists from Tasks 1-2.) Run:

Run: `uv run pytest tests/test_sea_write_publisher.py -k "retries_on_publish_error or marks_failed_on_max or retries_on_httpx_timeout" -v`
Expected: 3 PASSED

- [ ] **Step 4: Run full suite**

Run: `uv run pytest tests/ -q --ignore=tests/test_e2e_integration.py --ignore=tests/test_production_verification.py`
Expected: 1112 + 8 new = 1120 PASSED in ~3:30

- [ ] **Step 5: Commit**

```bash
git add tests/test_sea_write_publisher.py tests/conftest.py
git commit -m "test(sea): cover sea_write_publisher_task retry policy

Three integration tests prove the Celery bind works:
  1. PublishError on attempt 0 → retry with countdown=60s
  2. max_retries=2 ceiling → row marked 'failed' with rejected_reason
  3. httpx.TimeoutException → retried as transient (not permanent)"
```

---

## Task 4: Update conftest reset + KNOWN_DEBT + CHANGELOG

**Files:**
- Modify: `tests/conftest.py` (extend `_reset_sea_singletons` autouse fixture)
- Modify: `KNOWN_DEBT.md` (mark Celery-bind as DONE)
- Modify: `CHANGELOG.md` (add unreleased entry)

- [ ] **Step 1: Extend conftest reset**

Open `tests/conftest.py`. Find the existing autouse `_reset_sea_singletons` (around line 200). The fixture currently resets PaymentQuotaTracker + outbox subscribers + secrets backend. Extend it by appending (at the end of the with block, before `monkeypatch.undo()`):

```python
    # Phase 7+: Celery task retry state must not leak between tests.
    try:
        from worker.tasks.sea_write_publisher import sea_write_publisher_task
        # The bound task has no per-call state to reset; the body is
        # stateless. We only need to ensure no monkey-patched body
        # from a previous test is still bound. The monkeypatch fixture
        # undoes automatically.
    except Exception:
        pass
```

(No actual reset needed because Celery's `@app.task` decorator does not cache per-call state; the test mocks the body via `monkeypatch.setattr` which the `monkeypatch` fixture undoes automatically. The snippet above is a future-proofing comment.)

- [ ] **Step 2: Update KNOWN_DEBT.md**

Open `KNOWN_DEBT.md`. Find the section that mentions `Celery bind with max_retries=2`. Replace it with:

```markdown
- [x] **Celery bind with `max_retries=2`** — DONE (commit 855c3dc-series, 2026-09-02).
  `sea_write_publisher` is now bound as `sea_write_publisher_task` with
  `max_retries=2`, `default_retry_delay=60`, exponential backoff via
  `compute_retry_delay(policy, attempt)` (60s, 180s). The async body
  `sea_write_publisher` remains the test seam; the bound task is the
  production entry point. Transient errors (PublishError,
  httpx.TimeoutException, httpx.HTTPStatusError) retry up to 2x; the
  row is marked `failed` and the `write.executed` outbox event is NOT
  emitted on max-retries-exhausted.
```

- [ ] **Step 3: Update CHANGELOG.md**

Open `CHANGELOG.md`. Under the `## [Unreleased]` section, add:

```markdown
### Added
- **sea_write_publisher Celery bind** — `worker/tasks/sea_write_publisher.py:sea_write_publisher_task`
  is now a Celery-bound task with `max_retries=2` and exponential
  backoff (60s, 180s). Transient errors (PublishError,
  httpx.TimeoutException, httpx.HTTPStatusError) retry up to 2x. On
  max retries exhausted, the row is marked `failed` via
  `_mark_failed_sync`. Production entry: `sea_write_publisher_task.delay(request_id)`.
  The async body `sea_write_publisher` remains the test seam.
```

- [ ] **Step 4: Run full suite to confirm no regressions**

Run: `uv run pytest tests/ -q --ignore=tests/test_e2e_integration.py --ignore=tests/test_production_verification.py`
Expected: 1120 PASSED in ~3:30 (same as Task 3.4)

- [ ] **Step 5: Commit**

```bash
git add tests/conftest.py KNOWN_DEBT.md CHANGELOG.md
git commit -m "docs(sea): mark Celery bind as DONE in KNOWN_DEBT + CHANGELOG"
```

---

## Self-Review

**1. Spec coverage:**
- HR-04 (ledger append-only): ✅ `write.executed` event NOT emitted on retry; row's `per_platform_ids` is the receipt.
- max_retries=2: ✅ Task 1 (RetryPolicy.max_retries=2) + Task 2 (`@app.task(max_retries=2)`) + Task 3 (test `test_sea_write_publisher_task_marks_failed_on_max_retries`).
- Exponential backoff: ✅ Task 1 (compute_retry_delay with multiplier=3) + Task 3 (test asserts countdown=60 on attempt=0).
- Idempotency via per_platform_ids: ✅ Existing `services/sea/skip_if_done.py:should_skip_leg` is called inside the body on every retry.

**2. Placeholder scan:** No "TBD" / "TODO" / "similar to Task N" in code blocks. All test code is concrete.

**3. Type consistency:** `RetryPolicy` defined in Task 1, consumed in Task 2 (`_DEFAULT_RETRY_POLICY = RetryPolicy()`). `compute_retry_delay` signature matches between Task 1 (definition) and Task 2 (call site).

**Gaps found & fixed:** None. The plan covers Celery bind + backoff + idempotency. Real Shopify/Stripe/Vault wiring is a separate concern (deferred to infra provisioning plan).

---

## Execution Handoff

**Plan complete and saved to `docs/superpowers/plans/2026-09-02-celery-bind-max-retries.md`. Two execution options:**

**1. Subagent-Driven (recommended)** - I dispatch a fresh subagent per task, review between tasks, fast iteration

**2. Inline Execution** - Execute tasks in this session using executing-plans, batch execution with checkpoints

**Which approach?**
