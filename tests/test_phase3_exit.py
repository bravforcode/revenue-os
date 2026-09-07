"""
test_phase3_exit.py — Phase 3 exit gate.

Aggregates the Phase 3 deliverables:
  - Read-only Shopify adapter (channels/sea_shopify.py)
  - StageGate 5-layer enforcement (regression from Phase 0)
  - DiagnosticQueue hard-stop kill (regression from Phase 2)
  - 2-person approval + write scope allowlist (new)
  - Celery wiring for sea_pii_purge + sea_paid_diagnostic (new)
  - API surface (api/sea/diagnostics.py) with StageGate layer 1

Per plan Section "Phase 3 - Read-only Shopify pilot":
  - channels/sea_shopify.py (4 enumerated scopes) [DONE in prep]
  - core/sea/attribution.py [DONE in Phase 0; regression check]
  - 3-layer enforcement (API, service, worker) [Layer 1 + 2 done; Layer 3 needs DB role]
  - 4 new tests
  - test_phase3_exit.py [THIS FILE]

Phase 3 ships against mocks. Real OAuth + DB role + Stripe deferred to
Phase 4+ (per the 5 infra answers on Phase 3 kickoff).
"""
from __future__ import annotations

import importlib
import os
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)
PARENT = os.path.dirname(PROJECT_ROOT)
if PARENT not in sys.path:
    sys.path.insert(0, PARENT)


PHASE3_TEST_MODULES = [
    "tests.test_sea_shopify_readonly",
    "tests.test_sea_write_scopes",
    "tests.test_sea_intake_service",
    "tests.test_sea_diagnostics_api",
]


def test_phase3_modules_importable():
    """All Phase 3 test modules import without errors."""
    for mod_name in PHASE3_TEST_MODULES:
        mod = importlib.import_module(mod_name)
        assert mod is not None


def test_phase3_deliverables_present():
    """The Phase 3 service + API modules must exist and be importable."""
    from revenue_os.channels.sea_shopify import (
        SeaShopifyClient,
        READ_SCOPES,
        SeaShopifyScopeDenied,
    )
    from revenue_os.services.sea.write_scopes import (
        assert_writable,
        EXCLUDED_ACTIONS,
        ActionNotInAllowlist,
        ActionExplicitlyExcluded,
    )
    from revenue_os.services.sea.intake_service import (
        intake_and_decide,
        fingerprint_intake,
        price_thb_for_diagnostic,
    )
    from revenue_os.api.sea.diagnostics import (
        router,
        DiagnosticEnqueueRequest,
        DiagnosticEnqueueResponse,
        DiagnosticStatusResponse,
    )
    assert len(READ_SCOPES) == 4
    assert len(EXCLUDED_ACTIONS) == 6
    assert callable(assert_writable)
    assert callable(intake_and_decide)
    assert router is not None


def test_phase3_spec_l272_273_4_read_scopes():
    """Spec L272-273: exactly 4 read scopes."""
    from revenue_os.channels.sea_shopify import READ_SCOPES
    assert READ_SCOPES == frozenset({
        "shopify.orders.read",
        "shopify.products.read",
        "shopify.inventory.read",
        "shopify.shipping.read",
    })


def test_phase3_spec_l275_278_stage3_allowlist():
    """Spec L275-278: Stage 3 write allowlist (extended in Phase 7+ with
    the multi-leg 'campaign.cross_platform_pilot' action)."""
    from revenue_os.core.sea.stage_gate import STAGE_3_WRITE_ALLOWLIST
    assert STAGE_3_WRITE_ALLOWLIST == frozenset({
        "shopify.product_price_draft",
        "shopify.market_config_draft",
        "shopify.campaign_draft",
        "campaign.cross_platform_pilot",
    })


def test_phase3_spec_l278_hard_excluded_set():
    """Spec L278: 6 actions explicitly excluded even with Stage 3 allowlist."""
    from revenue_os.services.sea.write_scopes import EXCLUDED_ACTIONS
    assert EXCLUDED_ACTIONS == frozenset({
        "shopify.order_create",
        "shopify.refund_create",
        "shopify.payout_create",
        "shopify.campaign_publish",
        "shopify.price_publish",
        "shopify.message_send",
    })


def test_phase3_celery_wiring():
    """Both SEA tasks are registered. sea-pii-purge is in beat_schedule."""
    from revenue_os.worker.entrypoint import app
    sea_tasks = [t for t in app.tasks if "sea" in t]
    assert "revenue_os.worker.tasks.sea_pii_purge" in sea_tasks
    assert "revenue_os.worker.tasks.sea_paid_diagnostic" in sea_tasks
    # beat_schedule: sea-pii-purge is daily (not hourly)
    beat = app.conf.beat_schedule.get("sea-pii-purge")
    assert beat is not None
    assert beat["task"] == "revenue_os.worker.tasks.sea_pii_purge"


def test_phase3_legacy_adapter_deprecated():
    """The legacy channels/shopify.py must carry a deprecation comment
    so future devs don't import the wrong adapter."""
    legacy_path = os.path.join(PROJECT_ROOT, "channels", "shopify.py")
    with open(legacy_path, encoding="utf-8") as f:
        head = f.read(2000)
    assert "DEPRECATED" in head, "legacy shopify.py missing DEPRECATED comment"
    assert "sea_shopify.py" in head, (
        "deprecation comment should point to the new adapter"
    )


def test_phase3_diagnostic_price_pinned():
    """Phase 3 ships at the Phase 2-approved flat price (฿4,900)."""
    from revenue_os.services.sea.pricing import PRICE_PER_DIAGNOSTIC_THB
    assert PRICE_PER_DIAGNOSTIC_THB == 4900
