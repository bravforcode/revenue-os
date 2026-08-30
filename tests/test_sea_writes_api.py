"""
test_sea_writes_api.py — Phase 4 agency write endpoint tests.

Tests the 2-step handshake:
  - POST /preflight: 2-person approval -> approval_id
  - POST /execute: consume approval -> fire mocked write
  - GET /{approval_id}: status

Phase 4 = mocked writes; tests the flow end-to-end through the API.
"""
from __future__ import annotations

import pytest
import pytest_asyncio

from revenue_os.models import WriteApproval, WriteRequest

from tests.conftest import test_engine  # noqa: F401


TENANT = {
    "tenant_id": "t-001",
    "tenant_name": "Test Tenant",
    "plan": "internal",
}


@pytest_asyncio.fixture
async def db_session(test_engine):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    Session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as db:
        await db.execute(WriteRequest.__table__.delete())
        await db.execute(WriteApproval.__table__.delete())
        await db.commit()
        yield db


# ── Preflight ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_preflight_happy_path_returns_approval_id(db_session):
    from revenue_os.api.sea.writes import preflight_approval
    from revenue_os.api.sea.writes import WritePreflightRequest
    body = WritePreflightRequest(
        action="shopify.product_price_draft",
        payload={"price": 99.99},
        approver_1="alice",
        approver_2="bob",
    )
    resp = await preflight_approval(
        body=body, db=db_session, tenant=TENANT, _gate=None
    )
    assert resp.approval_id
    assert resp.action == "shopify.product_price_draft"
    assert resp.approver_1 == "alice"
    assert resp.approver_2 == "bob"


@pytest.mark.asyncio
async def test_preflight_rejects_non_allowlist_with_400(db_session):
    from fastapi import HTTPException
    from revenue_os.api.sea.writes import preflight_approval
    from revenue_os.api.sea.writes import WritePreflightRequest
    body = WritePreflightRequest(
        action="shopify.order_create",  # hard-excluded
        payload={},
        approver_1="alice",
        approver_2="bob",
    )
    with pytest.raises(HTTPException) as exc:
        await preflight_approval(
            body=body, db=db_session, tenant=TENANT, _gate=None
        )
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_preflight_rejects_same_approver_with_400(db_session):
    from fastapi import HTTPException
    from revenue_os.api.sea.writes import preflight_approval
    from revenue_os.api.sea.writes import WritePreflightRequest
    body = WritePreflightRequest(
        action="shopify.product_price_draft",
        payload={},
        approver_1="alice",
        approver_2="alice",  # same as approver_1
    )
    with pytest.raises(HTTPException) as exc:
        await preflight_approval(
            body=body, db=db_session, tenant=TENANT, _gate=None
        )
    assert exc.value.status_code == 400


# ── Execute ────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_execute_happy_path_consumes_approval_and_fires_write(db_session):
    from revenue_os.api.sea.writes import (
        preflight_approval,
        execute_approved_write,
    )
    from revenue_os.api.sea.writes import (
        WritePreflightRequest,
        WriteExecuteRequest,
    )
    body = WritePreflightRequest(
        action="shopify.product_price_draft",
        payload={"price": 99.99},
        approver_1="alice",
        approver_2="bob",
    )
    pre = await preflight_approval(
        body=body, db=db_session, tenant=TENANT, _gate=None
    )
    exec_body = WriteExecuteRequest(approval_id=pre.approval_id)
    resp = await execute_approved_write(
        body=exec_body, db=db_session, tenant=TENANT, _gate=None
    )
    assert resp.approval_id == pre.approval_id
    assert resp.action == "shopify.product_price_draft"
    assert resp.status == "executed"
    assert resp.result["mocked"] is True


@pytest.mark.asyncio
async def test_execute_unknown_approval_id_returns_404(db_session):
    from fastapi import HTTPException
    from revenue_os.api.sea.writes import execute_approved_write
    from revenue_os.api.sea.writes import WriteExecuteRequest
    with pytest.raises(HTTPException) as exc:
        await execute_approved_write(
            body=WriteExecuteRequest(approval_id="nonexistent-id-12345"),
            db=db_session,
            tenant=TENANT,
            _gate=None,
        )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_execute_double_consume_returns_409(db_session):
    from fastapi import HTTPException
    from revenue_os.api.sea.writes import (
        preflight_approval,
        execute_approved_write,
    )
    from revenue_os.api.sea.writes import (
        WritePreflightRequest,
        WriteExecuteRequest,
    )
    body = WritePreflightRequest(
        action="shopify.product_price_draft",
        payload={},
        approver_1="alice",
        approver_2="bob",
    )
    pre = await preflight_approval(
        body=body, db=db_session, tenant=TENANT, _gate=None
    )
    exec_body = WriteExecuteRequest(approval_id=pre.approval_id)
    await execute_approved_write(
        body=exec_body, db=db_session, tenant=TENANT, _gate=None
    )
    # Second consume
    with pytest.raises(HTTPException) as exc:
        await execute_approved_write(
            body=exec_body, db=db_session, tenant=TENANT, _gate=None
        )
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_execute_cross_tenant_returns_404(db_session):
    """Bug #2 fix: cross-tenant access returns 404 (NOT 403) to prevent a
    tenant-existence oracle. The attacker cannot distinguish 'this ID
    exists in another tenant' from 'this ID does not exist'."""
    from fastapi import HTTPException
    from revenue_os.api.sea.writes import (
        preflight_approval,
        execute_approved_write,
    )
    from revenue_os.api.sea.writes import (
        WritePreflightRequest,
        WriteExecuteRequest,
    )
    body = WritePreflightRequest(
        action="shopify.product_price_draft",
        payload={},
        approver_1="alice",
        approver_2="bob",
    )
    pre = await preflight_approval(
        body=body, db=db_session, tenant=TENANT, _gate=None
    )
    other_tenant = {"tenant_id": "t-OTHER", "tenant_name": "Other", "plan": "internal"}
    with pytest.raises(HTTPException) as exc:
        await execute_approved_write(
            body=WriteExecuteRequest(approval_id=pre.approval_id),
            db=db_session,
            tenant=other_tenant,
            _gate=None,
        )
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_get_status_cross_tenant_returns_404(db_session):
    """Same Bug #2 fix for GET status."""
    from fastapi import HTTPException
    from revenue_os.api.sea.writes import (
        preflight_approval,
        get_approval_status,
    )
    from revenue_os.api.sea.writes import WritePreflightRequest
    body = WritePreflightRequest(
        action="shopify.product_price_draft",
        payload={},
        approver_1="alice",
        approver_2="bob",
    )
    pre = await preflight_approval(
        body=body, db=db_session, tenant=TENANT, _gate=None
    )
    other_tenant = {"tenant_id": "t-OTHER", "tenant_name": "Other", "plan": "internal"}
    with pytest.raises(HTTPException) as exc:
        await get_approval_status(
            approval_id=pre.approval_id,
            db=db_session,
            tenant=other_tenant,
            _gate=None,
        )
    assert exc.value.status_code == 404


# ── GET status ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_get_status_returns_active_approval(db_session):
    from revenue_os.api.sea.writes import (
        preflight_approval,
        get_approval_status,
    )
    from revenue_os.api.sea.writes import WritePreflightRequest
    body = WritePreflightRequest(
        action="shopify.product_price_draft",
        payload={},
        approver_1="alice",
        approver_2="bob",
    )
    pre = await preflight_approval(
        body=body, db=db_session, tenant=TENANT, _gate=None
    )
    status = await get_approval_status(
        approval_id=pre.approval_id, db=db_session, tenant=TENANT, _gate=None
    )
    assert status["approval_id"] == pre.approval_id
    assert status["status"] == "active"
    assert status["consumed_at"] is None


@pytest.mark.asyncio
async def test_get_status_returns_consumed_after_execute(db_session):
    from revenue_os.api.sea.writes import (
        preflight_approval,
        execute_approved_write,
        get_approval_status,
    )
    from revenue_os.api.sea.writes import (
        WritePreflightRequest,
        WriteExecuteRequest,
    )
    body = WritePreflightRequest(
        action="shopify.product_price_draft",
        payload={},
        approver_1="alice",
        approver_2="bob",
    )
    pre = await preflight_approval(
        body=body, db=db_session, tenant=TENANT, _gate=None
    )
    await execute_approved_write(
        body=WriteExecuteRequest(approval_id=pre.approval_id),
        db=db_session,
        tenant=TENANT,
        _gate=None,
    )
    status = await get_approval_status(
        approval_id=pre.approval_id, db=db_session, tenant=TENANT, _gate=None
    )
    assert status["status"] == "consumed"
    assert status["consumed_at"] is not None


@pytest.mark.asyncio
async def test_get_status_unknown_returns_404(db_session):
    from fastapi import HTTPException
    from revenue_os.api.sea.writes import get_approval_status
    with pytest.raises(HTTPException) as exc:
        await get_approval_status(
            approval_id="nonexistent-id-12345",
            db=db_session,
            tenant=TENANT,
            _gate=None,
        )
    assert exc.value.status_code == 404
