"""
test_sea_report.py — internal proof report writer (CSV + JSON).

Spec L122-125, L177-182: report must
  - be parseable as JSON + CSV
  - separate fact / assumption / recommendation
  - carry the schema_version
  - include generated_at (UTC)
  - have stable column order in CSV
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from revenue_os.core.sea.intake import (
    default_reporting_config,
    parse_orders_csv,
)
from revenue_os.schemas_pkg.sea_proof_to_profit import Decision
from revenue_os.services.sea.decision_engine import decide
from revenue_os.services.sea.report import Report


SAMPLE_ORDERS = """\
tenant_id,source,external_order_key,occurred_at,source_currency,item_subtotal,discounts,cogs,payment_fee,destination_country,item_quantities,source_version
t-001,synthetic,o-1,2026-08-30T11:00:00Z,THB,500.00,0,200,15,SG,1,v1
"""

NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


def _decision_fixture():
    cfg = default_reporting_config()
    orders = parse_orders_csv(SAMPLE_ORDERS).orders
    intake = parse_orders_csv(SAMPLE_ORDERS)
    d = decide(orders=orders, products=[], cfg=cfg, now=NOW)
    return d, intake, cfg


def test_report_from_decision_has_schema_version():
    d, intake, cfg = _decision_fixture()
    r = Report.from_decision(d, intake, cfg)
    assert r.schema_version == "sea-proof-to-profit/1"


def test_report_json_is_parseable_and_has_required_fields():
    d, intake, cfg = _decision_fixture()
    r = Report.from_decision(d, intake, cfg)
    payload = json.loads(r.to_json())
    assert payload["schema_version"] == "sea-proof-to-profit/1"
    assert payload["tenant_id"] == "t-001"
    assert payload["decision"] in ("go", "pause", "gather_data", "blocked")
    assert payload["reporting_currency"] == "THB"
    assert "fact" in payload
    assert "assumption" in payload
    assert "recommendation" in payload
    assert "stale_sources" in payload
    assert "warnings" in payload


def test_report_json_carries_utc_generated_at():
    d, intake, cfg = _decision_fixture()
    r = Report.from_decision(d, intake, cfg)
    payload = json.loads(r.to_json())
    assert payload["generated_at"].endswith("+00:00") or payload["generated_at"].endswith("Z")


def test_report_csv_is_parseable():
    d, intake, cfg = _decision_fixture()
    r = Report.from_decision(d, intake, cfg)
    text = r.to_csv()
    reader = csv.reader(io.StringIO(text))
    rows = list(reader)
    assert len(rows) == 2  # header + 1 data row
    # Header + values are equal in length.
    assert len(rows[0]) == len(rows[1])


def test_report_fact_assumption_recommendation_separation():
    d, intake, cfg = _decision_fixture()
    r = Report.from_decision(d, intake, cfg)
    payload = json.loads(r.to_json())
    # Fact = metric + counts
    assert "row_counts" in payload["fact"]
    # Assumption = pricing heuristic
    assert "pricing_action" in payload["assumption"]
    # Recommendation = decision + rationale
    assert "decision" in payload["recommendation"]
    assert "rationale" in payload["recommendation"]


def test_report_metric_set_in_fact_section():
    d, intake, cfg = _decision_fixture()
    r = Report.from_decision(d, intake, cfg)
    payload = json.loads(r.to_json())
    if d.metric_set is not None:
        assert "metric_set" in payload["fact"]
        assert payload["fact"]["metric_set"]["reporting_currency"] == "THB"
