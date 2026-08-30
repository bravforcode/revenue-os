"""
test_sea_intake.py — synthetic CSV intake (Phase 1).

Spec L103-105: "Validate schema, currency, timezone, duplicates, missing
values, tenant ownership, import idempotency."
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from revenue_os.core.sea.intake import (
    IntakeResult,
    default_reporting_config,
    merge_results,
    parse_orders_csv,
    parse_products_csv,
    validate_completeness_threshold,
)


SAMPLE_ORDERS = """\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,discounts,refunds,shipping_charged,tax,cogs,payment_fee,destination_country,item_quantities,source_version
t-001,synthetic,o-001,2026-08-30T12:00:00Z,THB,500.00,0,0,40,30,250,15,SG,2|1,v1
t-001,synthetic,o-002,2026-08-30T13:00:00Z,THB,750.00,0,0,0,45,400,22,SG,1,v1
t-001,synthetic,o-003,2026-08-30T14:00:00Z,THB,300.00,50,0,0,18,180,9,TH,1,v1
"""

SAMPLE_PRODUCTS = """\
tenant_id,source,external_product_key,observed_at,source_currency,price,cogs,source_version
t-001,synthetic,p-001,2026-08-30T11:00:00Z,THB,250.00,125.00,v1
t-001,synthetic,p-002,2026-08-30T11:00:00Z,THB,750.00,400.00,v1
"""

ORDERS_WITH_BAD_LINE = """\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,destination_country
t-001,synthetic,o-good,2026-08-30T12:00:00Z,THB,500.00,SG
t-001,synthetic,o-bad,not-a-timestamp,THB,500.00,SG
"""


def test_parse_orders_csv_returns_three_validated():
    result = parse_orders_csv(SAMPLE_ORDERS)
    assert len(result.orders) == 3
    assert result.errors == ()
    assert result.row_counts["order"] == 3
    assert result.row_counts["order_passing"] == 3
    assert result.completeness["order"] == 1.0


def test_parse_orders_csv_iso_zulu_is_utc():
    result = parse_orders_csv(SAMPLE_ORDERS)
    for o in result.orders:
        assert o.occurred_at.tzinfo is not None
        assert o.occurred_at.utcoffset().total_seconds() == 0


def test_parse_orders_csv_utc_without_z_is_utc():
    csv_text = SAMPLE_ORDERS.replace("Z", "")
    result = parse_orders_csv(csv_text)
    for o in result.orders:
        assert o.occurred_at.tzinfo is not None
        assert o.utcoffset if False else o.occurred_at.utcoffset().total_seconds() == 0


def test_parse_orders_csv_partial_failures_reported_per_line():
    result = parse_orders_csv(ORDERS_WITH_BAD_LINE)
    assert len(result.orders) == 1
    assert len(result.errors) == 1
    assert "line 3" in result.errors[0]
    assert result.row_counts["order_passing"] == 1
    assert result.completeness["order"] == 0.5


def test_parse_products_csv_returns_two_validated():
    result = parse_products_csv(SAMPLE_PRODUCTS)
    assert len(result.products) == 2
    assert result.errors == ()


def test_merge_results_combines_orders_and_products():
    a = parse_orders_csv(SAMPLE_ORDERS)
    b = parse_products_csv(SAMPLE_PRODUCTS)
    merged = merge_results(a, b)
    assert len(merged.orders) == 3
    assert len(merged.products) == 2
    assert merged.row_counts["order"] == 3
    assert merged.row_counts["product"] == 2


def test_validate_completeness_threshold_95():
    result = parse_orders_csv(ORDERS_WITH_BAD_LINE)
    failing = validate_completeness_threshold(result, threshold=0.95)
    assert len(failing) == 1
    assert "order" in failing[0]
    assert "50.0%" in failing[0]


def test_validate_completeness_threshold_passes_at_100():
    result = parse_orders_csv(SAMPLE_ORDERS)
    failing = validate_completeness_threshold(result, threshold=0.95)
    assert failing == []


def test_default_reporting_config_blocks_on_missing_fx():
    cfg = default_reporting_config()
    assert cfg.missing_fx_policy == "block_go"
    assert cfg.reporting_currency == "THB"
    assert cfg.fx_max_age_hours > 0
