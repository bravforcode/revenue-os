"""
test_phase4_exit.py — Phase 4 exit gate.

Aggregates the Phase 4 deliverables:
  - 2 new tables (revenue_os_write_approvals + revenue_os_write_requests)
  - 4 new audit events (write.requested/approved/rejected/executed)
  - Stored nonce + 2-person approval (write_approvals.py)
  - Agency endpoint (api/sea/writes.py): preflight + execute + status
  - Mounted in api/main.py under /api/sea
  - get_sea_tenant now uses get_current_user (with Phase 3 fallback)

Phase 4 = mocks only. Real OAuth + DB role + Stripe deferred to Phase 5+.
"""
from __future__ import annotations

import importlib
import os
import sys

import pytest
from .test_migration_baseline import migration_database, upgrade  # noqa: F401

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
PARENT = os.path.dirname(PROJECT_ROOT)
if PARENT not in sys.path:
    sys.path.insert(0, PARENT)


PHASE4_TEST_MODULES = [
    "tests.test_sea_write_approvals",
    "tests.test_sea_writes_api",
]


def test_phase4_modules_importable():
    for mod_name in PHASE4_TEST_MODULES:
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_phase4_deliverables_present():
    from revenue_os.services.sea.write_approvals import (
        create_approval,
        consume_approval,
        record_request,
        mark_executed,
    )
    from revenue_os.api.sea.writes import (
        router,
        WritePreflightRequest,
        WriteExecuteRequest,
    )
    from revenue_os.models import (
        WriteApproval as WriteApprovalORM,
        WriteRequest as WriteRequestORM,
    )
    assert callable(create_approval)
    assert callable(consume_approval)
    assert callable(record_request)
    assert callable(mark_executed)
    assert router is not None
    assert WriteApprovalORM is not None
    assert WriteRequestORM is not None


def test_phase4_4_new_audit_events():
    """ALL_EVENTS now has 28 entries (24 from Phase 3 + 4 Phase 4 writes)."""
    from revenue_os.core.sea.audit_chain import ALL_EVENTS
    assert len(ALL_EVENTS) == 28
    for e in (
        "write.requested", "write.approved",
        "write.rejected", "write.executed",
    ):
        assert e in ALL_EVENTS


def test_phase4_db_schema_has_2_new_tables(migration_database):
    """revenue_os_write_approvals + revenue_os_write_requests must exist
    in the DB (alembic 005_sea_phase4 applied)."""
    import asyncio
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    url, _ = migration_database
    upgrade(url, "head")

    async def check():
        eng = create_async_engine(url)
        try:
            async with eng.connect() as conn:
                for tbl in (
                    "revenue_os_write_approvals",
                    "revenue_os_write_requests",
                ):
                    exists = (
                        await conn.execute(
                            text(
                                "SELECT 1 FROM pg_tables "
                                "WHERE schemaname='public' AND tablename=:t"
                            ),
                            {"t": tbl},
                        )
                    ).scalar()
                    assert exists == 1, f"table {tbl} does not exist"
                    # alembic head. Phase 6 added 006_sea_phase6_leg_state
                    # to extend ck_write_request_status with 'uploading'.
                    # Later heads (007 tenant memberships, 008 user
                    # accounts) also satisfy "006 or later".
                    version = (
                        await conn.execute(
                            text("SELECT version_num FROM alembic_version")
                        )
                    ).scalar()
                    assert version in (
                        "006_sea_phase6_leg_state",
                        "007_sea_tenant_memberships",
                        "008_user_accounts",
                        "009_auto_post", "010_outreach_billing",
                    ), (
                        f"alembic head is {version}"
                    )
        finally:
            await eng.dispose()

    asyncio.run(check())


def test_phase4_writes_router_includes_preflight_and_execute():
    """The writes router must expose the 3 endpoints."""
    from revenue_os.api.sea.writes import router
    paths = sorted(route.path for route in router.routes)
    # 3 routes: /preflight, /execute, /{approval_id}
    assert any("/preflight" in p for p in paths)
    assert any("/execute" in p for p in paths)
    assert any(p.endswith("/{approval_id}") for p in paths)


def test_phase4_no_double_prefix_in_mounted_app():
    """Bug #1 regression: walk the mounted app.routes to confirm the
    documented URLs (/api/sea/diagnostics, /api/sea/writes/...) are
    reachable, NOT the doubled /api/sea/api/sea/... paths.

    This test inspects the OpenAPI spec (the source of truth for what
    real HTTP traffic will see) and asserts:
      - /api/sea/diagnostics, /api/sea/diagnostics/{batch_id} exist
      - /api/sea/writes/preflight, /api/sea/writes/execute,
        /api/sea/writes/{approval_id} exist
      - the doubled paths /api/sea/api/sea/... do NOT exist"""
    import os
    import sys
    # Importing api.main runs load_dotenv(), which picks up the dev
    # C:\revenue_os\.env (APP_ENV=development) and would otherwise leak
    # it process-wide, flipping every later APP_ENV-branching test
    # (e.g. TestAPIHealth) into dev expectations. Snapshot/restore.
    _env_before = dict(os.environ)
    try:
        sys.path.insert(0, "C:\\")
        import graxia.packages.revenue_os  # noqa: F401 -- load shim
        from api.main import create_app
    finally:
        os.environ.clear()
        os.environ.update(_env_before)
    from fastapi.testclient import TestClient

    app = create_app()
    client = TestClient(app)
    spec = client.get("/openapi.json").json()
    paths = set(spec.get("paths", {}).keys())

    # Required paths MUST exist
    required = {
        "/api/sea/diagnostics",
        "/api/sea/diagnostics/{batch_id}",
        "/api/sea/writes/preflight",
        "/api/sea/writes/execute",
        "/api/sea/writes/{approval_id}",
    }
    missing = required - paths
    assert not missing, f"missing required SEA paths: {missing}"

    # Doubled paths MUST NOT exist (catches Bug #1)
    doubled = {p for p in paths if "/api/sea/api/sea" in p}
    assert not doubled, f"DOUBLE PREFIX BUG: paths {doubled}"


def test_phase4_main_mounts_sea_routers():
    """api/main.py must include the sea.diagnostics + sea.writes routers."""
    main_path = os.path.join(PROJECT_ROOT, "api", "main.py")
    with open(main_path, encoding="utf-8") as f:
        main_src = f.read()
    assert "sea_diagnostics_router" in main_src
    assert "sea_writes_router" in main_src
    assert "/api/sea" in main_src


# NOTE: test_phase4_get_sea_tenant_documents_phase5_replacement removed in
# Phase 5 — the stub was REPLACED by api/sea/auth.py:get_sea_tenant which
# delegates to the real api.deps.get_current_user + auth_service. See
# tests/test_sea_auth.py for the new contract.


def test_phase4_pilot_price_pinned():
    """Diagnostic price (Phase 2) carries over to Phase 4."""
    from revenue_os.services.sea.pricing import PRICE_PER_DIAGNOSTIC_THB
    assert PRICE_PER_DIAGNOSTIC_THB == 4900
