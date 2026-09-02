"""
tests/test_sea_write_publisher.py — Phase 6 sea_write_publisher worker.

Asserts:
  1. Publishes a fresh request (pending -> uploading -> executed).
  2. Skip-if-done: a request with per_platform_ids['shopify'] already
     set -> second publish SKIPS, no double-publish.
  3. Fold failure: a leg error -> mark_failed, status='failed'.
  4. request_id not found -> returns request_not_found (no raise).
  5. Invalid request_id (not a UUID) -> ValueError (caller's problem).
  6. per_platform_ids is accumulated across multiple legs.
  7. _mock_published_id returns a deterministic-looking id per platform.
  8. fire_leg override lets tests inject platform errors.
"""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from revenue_os.models import WriteApproval as WriteApprovalORM
from revenue_os.models import WriteRequest as WriteRequestORM
from revenue_os.services.sea.skip_if_done import (
    STATUS_EXECUTED,
    STATUS_FAILED,
)
from revenue_os.worker.tasks.sea_write_publisher import (
    PublishError,
    RetryPolicy,
    _mock_published_id,
    compute_retry_delay,
    sea_write_publisher,
)


async def _make_request(
    db_session: AsyncSession,
    *,
    tenant_id: str = "t-1",
    action: str = "shopify.product_price_draft",
    result: dict | None = None,
) -> WriteRequestORM:
    """Insert a fresh WriteApproval + WriteRequest pair."""
    approval = WriteApprovalORM(
        approval_id=f"pub_test_{uuid4().hex[:8]}",
        tenant_id=tenant_id,
        requester="carol@graxia",
        approver_1="alice@graxia",
        approver_2="bob@graxia",
        action=action,
        payload={},
        approved_at=datetime.now(tz=UTC),
        expires_at=datetime.now(tz=UTC)
        + __import__("datetime").timedelta(hours=24),
        status="active",
    )
    db_session.add(approval)
    await db_session.flush()
    request_row = WriteRequestORM(
        approval_id=approval.approval_id,
        tenant_id=tenant_id,
        action=action,
        status="pending",
        result=result or {},
        requester="carol@graxia",
    )
    db_session.add(request_row)
    await db_session.flush()
    return request_row


@pytest.mark.anyio
async def test_publishes_fresh_request(db_session: AsyncSession):
    """Pending -> uploading -> executed with shopify id from the
    real wire (mock-friendly; no HTTP since SHOPIFY_API_KEY is unset)."""
    row = await _make_request(db_session)
    assert row.status == "pending"
    out = await sea_write_publisher(db_session, request_id=row.id)
    assert out["status"] == "executed"
    assert "shopify" in out["per_platform_ids"]
    assert row.status == STATUS_EXECUTED
    # The real wire (mock-friendly) returns a ProductVariant gid.
    assert row.result["per_platform_ids"]["shopify"].startswith("gid://shopify/")


@pytest.mark.anyio
async def test_skip_if_done_avoids_double_publish(db_session: AsyncSession):
    """A pre-existing per_platform_ids[shopify] -> second publish skips it."""
    existing_id = "gid://shopify/Product/EXISTING"
    row = await _make_request(
        db_session, result={"per_platform_ids": {"shopify": existing_id}},
    )
    # First call from request_creation. The second call here should
    # detect the existing id and skip.
    out = await sea_write_publisher(db_session, request_id=row.id)
    assert out["status"] == "executed"
    assert out["per_platform_ids"]["shopify"] == existing_id
    assert "shopify" in out["skipped"]


@pytest.mark.anyio
async def test_leg_error_flips_status_to_failed(db_session: AsyncSession):
    """A leg error from fire_leg -> mark_failed + status='failed'."""
    row = await _make_request(db_session)

    async def bad_fire_leg(platform, _request):
        raise RuntimeError("simulated 503 from shopify")

    with pytest.raises(PublishError):
        await sea_write_publisher(
            db_session, request_id=row.id, fire_leg=bad_fire_leg,
        )
    assert row.status == STATUS_FAILED
    assert row.rejected_reason is not None
    assert "simulated 503" in row.rejected_reason


@pytest.mark.anyio
async def test_request_not_found_returns_not_found_status(db_session: AsyncSession):
    """Unknown request_id -> returns 'failed' with reason='request_not_found'
    (does NOT raise — the worker treats this as a terminal failure)."""
    out = await sea_write_publisher(db_session, request_id=uuid4())
    assert out["status"] == "failed"
    assert out["reason"] == "request_not_found"


@pytest.mark.anyio
async def test_invalid_request_id_raises_value_error(db_session: AsyncSession):
    """Non-UUID request_id -> ValueError (caller's problem)."""
    with pytest.raises(ValueError):
        await sea_write_publisher(db_session, request_id="not-a-uuid")


@pytest.mark.anyio
async def test_per_platform_ids_accumulate_across_legs(db_session: AsyncSession):
    """If the action has multiple platforms, ids accumulate.

    Phase 6 mock: every allowlist action fires ONE shopify leg. We
    simulate a multi-leg path by pre-seeding a non-allowlist id and
    verifying the function does NOT touch it. (Multi-leg actions
    will land in Phase 7+ when we register more platforms.)
    """
    row = await _make_request(
        db_session, result={"per_platform_ids": {"tiktok": "tt_seed"}},
    )
    out = await sea_write_publisher(db_session, request_id=row.id)
    # The seeded tiktok id must survive (it's a foreign id we never
    # touch); shopify gets a fresh mock id.
    assert out["per_platform_ids"]["tiktok"] == "tt_seed"
    assert "shopify" in out["per_platform_ids"]


def test_mock_published_id_format_per_platform():
    """_mock_published_id returns the right format per platform."""
    rid = "test-request-1"
    shopify_id = _mock_published_id("shopify", rid)
    tiktok_id = _mock_published_id("tiktok", rid)
    meta_id = _mock_published_id("meta", rid)
    unknown_id = _mock_published_id("unknown-platform", rid)
    assert shopify_id.startswith("gid://shopify/Product/")
    assert tiktok_id.startswith("tt_pub_")
    assert meta_id.startswith("meta_")
    assert unknown_id.startswith("unknown-platform_")


def test_mock_published_id_is_unique_per_call():
    """Two calls return different nonces (no idempotent collision in mock)."""
    rid = "test-request-1"
    a = _mock_published_id("shopify", rid)
    b = _mock_published_id("shopify", rid)
    assert a != b


@pytest.mark.anyio
async def test_fire_leg_override_can_succeed(db_session: AsyncSession):
    """fire_leg override that returns a custom id -> recorded in result."""
    row = await _make_request(db_session)

    async def good_fire_leg(platform, _request):
        return f"custom_{platform}_id"

    out = await sea_write_publisher(
        db_session, request_id=row.id, fire_leg=good_fire_leg,
    )
    assert out["per_platform_ids"]["shopify"] == "custom_shopify_id"


# ── Retry policy unit tests (Celery bind Phase 7+) ────────────────

def test_compute_retry_delay_default_policy():
    """Retry #0 → 60s, #1 → 180s, #2 → 360s (capped at Celery's task_time_limit)."""
    policy = RetryPolicy()
    assert compute_retry_delay(policy, attempt=0) == 60
    assert compute_retry_delay(policy, attempt=1) == 180
    # attempt=2 uncapped = 60 * 3^2 = 540, but cap = 360 (HR-04).
    assert compute_retry_delay(policy, attempt=2) == 360


def test_compute_retry_delay_caps_at_360s():
    """Delay must never exceed Celery's task_time_limit=360s (HR-04)."""
    policy = RetryPolicy(base_delay_seconds=200, multiplier=5)
    # 200 * 5^0 = 200, *5^1 = 1000 → cap to 360
    assert compute_retry_delay(policy, attempt=0) == 200
    assert compute_retry_delay(policy, attempt=1) == 360  # capped
    assert compute_retry_delay(policy, attempt=2) == 360  # capped


def test_retry_policy_max_retries_default():
    """max_retries=2 is the HR-04 ceiling."""
    assert RetryPolicy().max_retries == 2


# ── Celery-bound task tests ───────────────────────────────────────

def test_sea_write_publisher_task_is_registered():
    """The task MUST be registered under its fully-qualified name so the
    Celery app registry can find it. @shared_task registers the task
    on the Celery app via celery._state (the current/default app)."""
    from celery import current_app
    target_name = "revenue_os.worker.tasks.sea_write_publisher.sea_write_publisher_task"
    assert target_name in current_app.tasks, (
        f"task {target_name!r} not registered; "
        f"current app tasks (first 5): {list(current_app.tasks.keys())[:5]}"
    )


def test_sea_write_publisher_task_max_retries_is_2():
    """HR-04: max_retries=2 ceiling."""
    from revenue_os.worker.tasks.sea_write_publisher import sea_write_publisher_task
    # @shared_task returns a Task instance with .max_retries attribute.
    assert sea_write_publisher_task.max_retries == 2


# ── Retry path tests (Phase 7+) ───────────────────────────────────
# These tests prove the bound task's retry policy works end-to-end.
# We mock the async body + the celery self.retry() method directly,
# so no real DB / Celery broker is needed.

def test_sea_write_publisher_task_retries_on_publish_error(monkeypatch):
    """PublishError on attempt 0 → task retries with countdown=60s.

    We mock the body to raise PublishError, then call the sync
    wrapper directly with a fake self that captures retry() calls.
    """
    from revenue_os.worker.tasks.sea_write_publisher import (
        PublishError,
        _run_publisher_sync,
    )

    async def _failing_body(db, *, request_id, fire_leg=None):
        raise PublishError("simulated leg failure")

    monkeypatch.setattr(
        "revenue_os.worker.tasks.sea_write_publisher.sea_write_publisher",
        _failing_body,
    )

    mark_failed_called: list = []
    def _spy_mark_failed(*args, **kwargs):
        mark_failed_called.append((args, kwargs))
    monkeypatch.setattr(
        "revenue_os.worker.tasks.sea_write_publisher._mark_failed_sync",
        _spy_mark_failed,
    )

    retry_calls: list = []
    class _Sentinel(Exception):
        pass

    class _FakeRequest:
        retries = 0

    class _FakeSelf:
        request = _FakeRequest()

        def retry(self, *, exc, countdown):
            retry_calls.append({"exc": exc, "countdown": countdown})
            raise _Sentinel(f"retry({countdown}s, exc={exc!r})")

    with pytest.raises(_Sentinel):
        _run_publisher_sync(_FakeSelf(), request_id="00000000-0000-0000-0000-000000000000")

    assert len(retry_calls) == 1
    assert isinstance(retry_calls[0]["exc"], PublishError)
    assert retry_calls[0]["countdown"] == 60  # attempt=0 → 60s
    assert len(mark_failed_called) == 0  # NOT called — below ceiling


def test_sea_write_publisher_task_marks_failed_on_max_retries(monkeypatch):
    """After 2 retries, the row is marked `failed` (HR-04: no third retry)."""
    from revenue_os.worker.tasks.sea_write_publisher import (
        PublishError,
        _run_publisher_sync,
    )

    async def _failing_body(db, *, request_id, fire_leg=None):
        raise PublishError("simulated permanent failure")

    monkeypatch.setattr(
        "revenue_os.worker.tasks.sea_write_publisher.sea_write_publisher",
        _failing_body,
    )

    mark_failed_called: list = []
    def _spy_mark_failed(request_id, *, reason):
        mark_failed_called.append({"request_id": request_id, "reason": reason})
    monkeypatch.setattr(
        "revenue_os.worker.tasks.sea_write_publisher._mark_failed_sync",
        _spy_mark_failed,
    )

    class _Sentinel(Exception):
        pass

    class _FakeRequest:
        retries = 2  # at the ceiling

    class _FakeSelf:
        request = _FakeRequest()

        def retry(self, *, exc, countdown):
            raise _Sentinel(f"retry({countdown}s, exc={exc!r})")

    with pytest.raises(PublishError, match="simulated permanent failure"):
        _run_publisher_sync(
            _FakeSelf(), request_id="00000000-0000-0000-0000-000000000000",
        )

    assert len(mark_failed_called) == 1
    assert "simulated permanent failure" in mark_failed_called[0]["reason"]


def test_sea_write_publisher_task_retries_on_httpx_timeout(monkeypatch):
    """httpx.TimeoutException → retried as transient (not permanent)."""
    import httpx
    from revenue_os.worker.tasks.sea_write_publisher import _run_publisher_sync

    async def _timeout_body(db, *, request_id, fire_leg=None):
        raise httpx.TimeoutException("simulated 30s timeout", request=None)

    monkeypatch.setattr(
        "revenue_os.worker.tasks.sea_write_publisher.sea_write_publisher",
        _timeout_body,
    )

    retry_calls: list = []
    class _Sentinel(Exception):
        pass

    class _FakeRequest:
        retries = 0

    class _FakeSelf:
        request = _FakeRequest()

        def retry(self, *, exc, countdown):
            retry_calls.append({"exc": exc, "countdown": countdown})
            raise _Sentinel(f"retry({countdown}s, exc={exc!r})")

    with pytest.raises(_Sentinel):
        _run_publisher_sync(
            _FakeSelf(), request_id="00000000-0000-0000-0000-000000000000",
        )

    assert len(retry_calls) == 1
    assert isinstance(retry_calls[0]["exc"], httpx.TimeoutException)
    assert retry_calls[0]["countdown"] == 60


# ── Per-platform dispatcher tests (Phase 7+) ──────────────────────
# These tests exercise _real_publish_for_platform directly with a
# stub request_row. No DB needed.

class _StubRequestRow:
    """Minimal stand-in for WriteRequestORM — just enough attributes
    for the dispatcher to read `action` and `id`."""
    def __init__(self, action: str, request_id: str = "stub-1"):
        self.action = action
        self.id = request_id


def test_dispatcher_routes_shopify_to_shopify_publisher(monkeypatch):
    """platform='shopify' → _real_publish_shopify called."""
    from revenue_os.worker.tasks.sea_write_publisher import _real_publish_for_platform

    called_with: list = []

    async def _fake_shopify(row, platform, approval_payload=None):
        called_with.append((row, platform, approval_payload))
        return "gid://shopify/Product/abc"

    monkeypatch.setattr(
        "revenue_os.worker.tasks.sea_write_publisher._real_publish_shopify",
        _fake_shopify,
    )

    row = _StubRequestRow(action="shopify.product_price_draft")
    import asyncio
    published_id = asyncio.get_event_loop().run_until_complete(
        _real_publish_for_platform("shopify", row, approval_payload={"a": 1})
    )
    assert published_id == "gid://shopify/Product/abc"
    assert called_with[0][0] is row
    assert called_with[0][1] == "shopify"
    assert called_with[0][2] == {"a": 1}


def test_dispatcher_routes_tiktok_to_sea_tiktok_client(monkeypatch):
    """platform='tiktok' → SeaTikTokClient.publish called, returns id."""
    from revenue_os.worker.tasks.sea_write_publisher import _real_publish_for_platform
    from revenue_os.services.sea import tiktok_sdk

    published_args: list = []

    class _FakeClient:
        async def publish(self, *, action, payload):
            published_args.append((action, payload))
            return {"id": "tt_stub_123", "mock": True}

    monkeypatch.setattr(tiktok_sdk, "SeaTikTokClient", lambda **kw: _FakeClient())

    row = _StubRequestRow(action="campaign.cross_platform_pilot")
    import asyncio
    published_id = asyncio.get_event_loop().run_until_complete(
        _real_publish_for_platform("tiktok", row, approval_payload={"x": 2})
    )
    assert published_id == "tt_stub_123"
    assert published_args == [("campaign.cross_platform_pilot", {"x": 2})]


def test_dispatcher_routes_meta_to_sea_meta_client(monkeypatch):
    """platform='meta' → SeaMetaClient.publish called, returns id."""
    from revenue_os.worker.tasks.sea_write_publisher import _real_publish_for_platform
    from revenue_os.services.sea import meta_sdk

    published_args: list = []

    class _FakeClient:
        async def publish(self, *, action, payload):
            published_args.append((action, payload))
            return {"id": "meta_stub_456", "mock": True}

    monkeypatch.setattr(meta_sdk, "SeaMetaClient", lambda **kw: _FakeClient())

    row = _StubRequestRow(action="campaign.cross_platform_pilot")
    import asyncio
    published_id = asyncio.get_event_loop().run_until_complete(
        _real_publish_for_platform("meta", row, approval_payload={"y": 3})
    )
    assert published_id == "meta_stub_456"
    assert published_args == [("campaign.cross_platform_pilot", {"y": 3})]


def test_dispatcher_unknown_platform_falls_back_to_mock(monkeypatch):
    """Unknown platform → _mock_published_id returns deterministic id."""
    from revenue_os.worker.tasks.sea_write_publisher import _real_publish_for_platform

    row = _StubRequestRow(action="unknown.action", request_id="row-xyz")
    import asyncio
    published_id = asyncio.get_event_loop().run_until_complete(
        _real_publish_for_platform("unknown_platform", row)
    )
    assert published_id.startswith("unknown_platform_")
