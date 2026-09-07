"""
test_phase1_exit.py — Phase 1 exit gate.

Aggregates the Phase 1 deliverables into a single runnable file.

Required:
  - Synthetic fixtures loaded without DB pollution
  - Decision engine produces deterministic margin/break-even
  - Kill-switch blocks report generation when active
  - Report output is schema-validated

Each requirement is exercised by the per-file test; the exit file
imports them and asserts they exist + that the entry points are present.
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


PHASE1_TEST_MODULES = [
    "tests.test_sea_intake",
    "tests.test_sea_decision",
    "tests.test_sea_report",
    "tests.test_sea_fx_fixtures",
    "tests.test_sea_pii_crypto",
]


def test_phase1_modules_importable():
    """All Phase 1 test modules import without errors."""
    for mod_name in PHASE1_TEST_MODULES:
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_phase1_deliverables_present():
    """The Phase 1 service modules must exist and be importable."""
    from revenue_os.core.sea.intake import (
        parse_orders_csv,
        parse_products_csv,
        default_reporting_config,
    )
    from revenue_os.services.sea.decision_engine import decide, TenantDecision
    from revenue_os.services.sea.report import Report
    from revenue_os.core.sea.fx_fixtures import lookup
    from revenue_os.services.sea import pii_quarantine_service

    assert callable(parse_orders_csv)
    assert callable(parse_products_csv)
    assert callable(default_reporting_config)
    assert callable(decide)
    assert callable(Report.from_decision)
    assert callable(lookup)
    assert hasattr(pii_quarantine_service, "request_quarantine")


def test_schema_validation_constant():
    """The report schema_version is a stable string for downstream parsers."""
    from revenue_os.services.sea.report import Report
    assert Report.SCHEMA_VERSION == "sea-proof-to-profit/1"


def test_phase1_decision_enum_has_four_values():
    """The Decision enum has exactly the 4 states from spec L186-188."""
    from revenue_os.schemas_pkg.sea_proof_to_profit import Decision
    assert {d.value for d in Decision} == {"go", "pause", "gather_data", "blocked"}


def test_db_schema_has_6_new_tables_and_audit_hash_chain(migration_database):
    """Migration 004_sea_phase0 must be applied (DB head)."""
    import asyncio
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    url, _ = migration_database
    upgrade(url, "head")

    async def check():
        eng = create_async_engine(url)
        try:
            async with eng.connect() as conn:
                version = (
                    await conn.execute(
                        text("SELECT version_num FROM alembic_version")
                    )
                ).scalar()
                assert version in (
                    "004_sea_phase0", "005_sea_phase4", "006_sea_phase6_leg_state",
                    # Later heads (007 tenant memberships, 008 user
                    # accounts) also satisfy "004 or later".
                    "007_sea_tenant_memberships", "008_user_accounts",
                    "009_auto_post", "010_outreach_billing",
                ), f"alembic head is {version}, expected 004_sea_phase0 or later"
                for tbl in (
                    "revenue_os_stage_gates",
                    "revenue_os_pii_workflow_registry",
                    "revenue_os_pii_quarantine",
                    "revenue_os_hypotheses",
                    "revenue_os_import_batches",
                    "revenue_os_fx_rates",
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
                prev = (
                    await conn.execute(
                        text(
                            "SELECT 1 FROM information_schema.columns "
                            "WHERE table_name='revenue_os_audit_logs' AND column_name='prev_hash'"
                        )
                    )
                ).scalar()
                evt = (
                    await conn.execute(
                        text(
                            "SELECT 1 FROM information_schema.columns "
                            "WHERE table_name='revenue_os_audit_logs' AND column_name='event_hash'"
                        )
                    )
                ).scalar()
                assert prev == 1, "AuditLog.prev_hash column missing"
                assert evt == 1, "AuditLog.event_hash column missing"
        finally:
            await eng.dispose()

    asyncio.run(check())
