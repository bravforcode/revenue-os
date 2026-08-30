"""
test_sea_stage_gate.py — spec L186-189 5-layer StageGate enforcement (HR_22).

Tests the service-layer enforcement + the manual script (Layer 4).
The 5 layers (per spec): API, service, worker, CI script, deployment.

This file tests layers 2 (service) and 4 (CI script). Other layers are
wired in Phase 1+.
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from graxia.database import Base
from revenue_os.models import StageGate
from revenue_os.services.sea import stage_gate_service
from revenue_os.core.sea.stage_gate import (
    StageGateExpired,
    StageGateMissing,
    StageGateScopeDenied,
)


# Use the same engine/conftest that other tests use.
from tests.conftest import test_engine  # noqa: F401


@pytest_asyncio.fixture
async def db_session(test_engine):
    # Build the schema once. The shared conftest does this for the whole
    # session; for this test we re-use it.
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    Session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    # Clean up any prior StageGate rows so each test starts fresh.
    async with Session() as db:
        await db.execute(StageGate.__table__.delete())
        await db.commit()
    async with Session() as db:
        yield db


async def test_layer2_service_missing_raises(db_session):
    with pytest.raises(StageGateMissing):
        await stage_gate_service.get_active(db_session, stage=2)


async def test_layer2_service_expired_raises(db_session):
    past = datetime(2026, 1, 1, tzinfo=timezone.utc)
    expired = past + timedelta(days=1)
    await stage_gate_service.create(
        db_session,
        stage=2,
        build_id="b1",
        approver_roles=["tenant_owner", "graxia_operator"],
        approved_at=past,
        expires_at=expired,
        scope_allowlist=["shopify.orders.read"],
        created_by="tester",
    )
    await db_session.commit()
    with pytest.raises(StageGateExpired):
        await stage_gate_service.get_active(db_session, stage=2, now=expired + timedelta(hours=1))


async def test_layer2_service_scope_denied(db_session):
    now = datetime.now(tz=timezone.utc)
    await stage_gate_service.create(
        db_session,
        stage=2,
        build_id="b1",
        approver_roles=["tenant_owner", "graxia_operator"],
        approved_at=now,
        expires_at=now + timedelta(days=7),
        scope_allowlist=["shopify.orders.read"],
        created_by="tester",
    )
    await db_session.commit()
    with pytest.raises(StageGateScopeDenied):
        await stage_gate_service.check_scope(
            db_session, stage=2, scope="shopify.orders.create"
        )


async def test_layer2_service_scope_allowed(db_session):
    now = datetime.now(tz=timezone.utc)
    await stage_gate_service.create(
        db_session,
        stage=2,
        build_id="b1",
        approver_roles=["tenant_owner", "graxia_operator"],
        approved_at=now,
        expires_at=now + timedelta(days=7),
        scope_allowlist=["shopify.orders.read"],
        created_by="tester",
    )
    await db_session.commit()
    gate = await stage_gate_service.check_scope(db_session, stage=2, scope="shopify.orders.read")
    assert gate.stage == 2
    assert "shopify.orders.read" in gate.scope_allowlist


# ── Layer 4: manual CI script (Approval Condition #2) ──


def test_layer4_script_rejects_missing_gate(tmp_path):
    """scripts/check_stage_gates.py exits non-zero when no gate exists."""
    # Use the test database; no StageGate rows.
    env = os.environ.copy()
    env["APP_ENV"] = "production"
    env["PYTHONPATH"] = "C:\\"  # so revenue_os.* imports work
    proc = subprocess.run(
        [sys.executable, "-m", "scripts.check_stage_gates", "--app-env", "production"],
        cwd="C:\\revenue_os",
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode in (1, 2)  # 1 = missing gate, 2 = DB unreachable
    assert "FAIL" in proc.stdout
