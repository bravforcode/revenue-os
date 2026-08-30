"""
test_sea_attribution_keys.py — spec L341-350 attribution key + late policy (HR_18).

Key: tenant_id + experiment_id + external_order_id + event_type
event_type ∈ {order.created, order.paid, order.refunded, order.fulfilled,
              order.partial_return, order.full_return}
Late event (>7d from observed to received) → tag late_attribution, exclude
from primary metrics. Duplicate → reject.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.sea.attribution import (
    AttributionDuplicate,
    build_key,
    check_incoming,
)
from schemas_pkg.sea_proof_to_profit import AttributionEventType


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


def test_event_type_enum_has_six_values():
    assert len(list(AttributionEventType)) == 6


def test_build_key_joins_with_pipe():
    k = build_key("t1", "exp1", "o1", AttributionEventType.ORDER_PAID)
    assert k.as_str() == "t1|exp1|o1|order.paid"


def test_unknown_event_type_rejected():
    with pytest.raises(ValueError):
        build_key("t1", "exp1", "o1", "order.smashed")


def test_duplicate_key_raises():
    k = build_key("t1", "exp1", "o1", AttributionEventType.ORDER_CREATED)
    with pytest.raises(AttributionDuplicate):
        check_incoming(
            k,
            event_observed_at=NOW,
            event_received_at=NOW,
            active_window_end=NOW + timedelta(days=30),
            already_seen_keys={k.as_str()},
        )


def test_late_event_tagged():
    k = build_key("t1", "exp1", "o1", AttributionEventType.ORDER_CREATED)
    v = check_incoming(
        k,
        event_observed_at=NOW,
        event_received_at=NOW + timedelta(days=8),
        active_window_end=NOW + timedelta(days=30),
        already_seen_keys=set(),
    )
    assert v.is_late
    assert not v.include_in_primary


def test_fresh_event_included_in_primary():
    k = build_key("t1", "exp1", "o1", AttributionEventType.ORDER_CREATED)
    v = check_incoming(
        k,
        event_observed_at=NOW,
        event_received_at=NOW + timedelta(hours=1),
        active_window_end=NOW + timedelta(days=30),
        already_seen_keys=set(),
    )
    assert not v.is_late
    assert v.in_active_window
    assert v.include_in_primary


def test_event_outside_active_window():
    k = build_key("t1", "exp1", "o1", AttributionEventType.ORDER_CREATED)
    v = check_incoming(
        k,
        event_observed_at=NOW,
        event_received_at=NOW + timedelta(hours=1),
        active_window_end=NOW - timedelta(days=1),  # window already closed
        already_seen_keys=set(),
    )
    assert not v.in_active_window
    assert not v.include_in_primary
