"""
test_sea_diagnostics_api.py — Phase 3 API surface (mocked DB).

Tests:
  - POST /api/sea/diagnostics enqueues a batch
  - POST /api/sea/diagnostics with same key returns duplicate
  - POST /api/sea/diagnostics when kill switch active -> 409
  - GET /api/sea/diagnostics/{id} returns status
  - GET /api/sea/diagnostics/{invalid-uuid} -> 400
  - GET /api/sea/diagnostics/{nonexistent-uuid} -> 404
  - Endpoint without StageGate -> 503
"""
from __future__ import annotations

import uuid

import pytest
import pytest_asyncio

from revenue_os.api.sea.diagnostics import (
    DiagnosticEnqueueRequest,
    DiagnosticEnqueueResponse,
    DiagnosticStatusResponse,
    get_queue,
)
from revenue_os.models import ImportBatch
from tests.conftest import test_engine  # noqa: F401


@pytest_asyncio.fixture
async def db_session(test_engine):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    Session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as db:
        await db.execute(ImportBatch.__table__.delete())
        await db.commit()
        yield db


# ── Pure-Python tests (no async) ─────────────────────────────────────────


def test_enqueue_request_schema():
    req = DiagnosticEnqueueRequest(
        source_system="sho",
        external_order_key="o-1",
        rows=[{"k": "v"}],
    )
    assert req.source_system == "sho"
    assert req.external_order_key == "o-1"
    assert req.schema_version == "v1"


def test_enqueue_response_schema():
    resp = DiagnosticEnqueueResponse(
        accepted=True,
        batch_id="12345",
        idempotency_key="k1",
        reason="enqueued",
        duplicate=False,
    )
    assert resp.accepted is True
    assert resp.duplicate is False


def test_status_response_schema_with_margin():
    resp = DiagnosticStatusResponse(
        batch_id="12345",
        status="completed",
        margin_thb="4063.65",
        margin_pct="0.8295",
        kill_signal=False,
        decision="go",
    )
    assert resp.decision == "go"
    assert resp.kill_signal is False


def test_get_queue_singleton():
    """The queue is a process-local singleton (Phase 3 in-process)."""
    from revenue_os.api.sea.diagnostics import get_queue as gq1
    from revenue_os.api.sea.diagnostics import get_queue as gq2
    assert gq1() is gq2()


def test_get_queue_attaches_redis_client_when_available(monkeypatch):
    """get_queue() wires the shared Redis client into the queue."""
    import revenue_os.api.sea.diagnostics as api_mod
    from revenue_os.core import redis_streams

    fake = object()
    monkeypatch.setattr(redis_streams, "get_sync_redis_client", lambda: fake)
    api_mod._queue_singleton = None
    try:
        q = api_mod.get_queue()
        assert q._redis is fake
    finally:
        api_mod._queue_singleton = None


def test_get_queue_degrades_without_redis(monkeypatch):
    """No Redis client: queue is purely in-memory (dev/tests)."""
    import revenue_os.api.sea.diagnostics as api_mod
    from revenue_os.core import redis_streams

    monkeypatch.setattr(redis_streams, "get_sync_redis_client", lambda: None)
    api_mod._queue_singleton = None
    try:
        q = api_mod.get_queue()
        assert q._redis is None
        assert q.check_kill() is False
    finally:
        api_mod._queue_singleton = None


def test_get_sync_redis_client_returns_none_without_url(monkeypatch):
    """No REDIS_URL: factory returns None (never raises)."""
    from revenue_os.core import redis_streams

    monkeypatch.delenv("REDIS_URL", raising=False)
    redis_streams.reset_sync_redis_client()
    try:
        assert redis_streams.get_sync_redis_client() is None
    finally:
        redis_streams.reset_sync_redis_client()


# ── Async DB tests ────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_enqueue_endpoint_happy_path(db_session):
    """POST /api/sea/diagnostics creates a row in revenue_os_import_batches."""
    from revenue_os.api.sea.diagnostics import enqueue_diagnostic
    body = DiagnosticEnqueueRequest(
        source_system="sho",
        external_order_key="o-001",
        rows=[{"k": "v"}],
    )
    tenant = {"tenant_id": "t-001", "tenant_name": "Test", "plan": "internal"}
    resp = await enqueue_diagnostic(body=body, db=db_session, tenant=tenant, _gate=None)
    assert resp.accepted is True
    assert resp.batch_id
    assert resp.duplicate is False
    assert len(get_queue()._pending) == 1


@pytest.mark.asyncio
async def test_enqueue_endpoint_duplicate_returns_existing(db_session):
    """Same external_order_key + same content = duplicate."""
    from revenue_os.api.sea.diagnostics import enqueue_diagnostic
    body = DiagnosticEnqueueRequest(
        source_system="sho",
        external_order_key="o-dup",
        rows=[{"k": "v"}],
    )
    tenant = {"tenant_id": "t-001", "tenant_name": "Test", "plan": "internal"}
    r1 = await enqueue_diagnostic(body=body, db=db_session, tenant=tenant, _gate=None)
    r2 = await enqueue_diagnostic(body=body, db=db_session, tenant=tenant, _gate=None)
    assert r1.accepted is True
    assert r2.accepted is True
    assert r2.duplicate is True
    assert r1.batch_id == r2.batch_id


@pytest.mark.asyncio
async def test_enqueue_endpoint_kill_switch_returns_409(db_session):
    from fastapi import HTTPException

    # Reset singleton + arm kill switch
    import revenue_os.api.sea.diagnostics as api_mod
    from revenue_os.api.sea.diagnostics import enqueue_diagnostic
    api_mod._queue_singleton = None
    q = api_mod.get_queue()
    q.arm_kill_switch()
    try:
        body = DiagnosticEnqueueRequest(
            source_system="sho",
            external_order_key="o-kill",
            rows=[{"k": "v"}],
        )
        tenant = {"tenant_id": "t-001", "tenant_name": "Test", "plan": "internal"}
        with pytest.raises(HTTPException) as exc:
            await enqueue_diagnostic(body=body, db=db_session, tenant=tenant, _gate=None)
        assert exc.value.status_code == 409
        assert "kill_switch" in str(exc.value.detail)
    finally:
        # disarm + reset singleton so other tests see a clean state
        q.disarm_kill_switch()
        api_mod._queue_singleton = None


@pytest.mark.asyncio
async def test_status_endpoint_returns_200_for_existing(db_session):
    """Seed a batch, then GET its status."""
    from revenue_os.api.sea.diagnostics import (
        enqueue_diagnostic,
        get_diagnostic_status,
    )

    body = DiagnosticEnqueueRequest(
        source_system="sho",
        external_order_key="o-status",
        rows=[{"k": "v"}],
    )
    tenant = {"tenant_id": "t-001", "tenant_name": "Test", "plan": "internal"}
    enq = await enqueue_diagnostic(body=body, db=db_session, tenant=tenant, _gate=None)
    status = await get_diagnostic_status(
        batch_id=enq.batch_id, db=db_session, _gate=None
    )
    assert status.batch_id == enq.batch_id
    assert status.status == "pending"


@pytest.mark.asyncio
async def test_status_endpoint_rejects_invalid_uuid(db_session):
    from fastapi import HTTPException

    from revenue_os.api.sea.diagnostics import get_diagnostic_status
    with pytest.raises(HTTPException) as exc:
        await get_diagnostic_status(batch_id="not-a-uuid", db=db_session, _gate=None)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_status_endpoint_returns_404_for_unknown(db_session):
    from fastapi import HTTPException

    from revenue_os.api.sea.diagnostics import get_diagnostic_status
    fake = str(uuid.uuid4())
    with pytest.raises(HTTPException) as exc:
        await get_diagnostic_status(batch_id=fake, db=db_session, _gate=None)
    assert exc.value.status_code == 404
