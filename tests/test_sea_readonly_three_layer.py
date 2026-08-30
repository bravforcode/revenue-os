"""
test_sea_readonly_three_layer.py — spec L266-269 3-layer read-only enforcement.

Defense layer 1 (API route rejection) is wired in Phase 1 — Phase 0 tests the
pure-Python policy + the operation allowlist/forbidden list.
"""
from __future__ import annotations

import pytest

from core.sea.policy.read_only import (
    PILOT_FORBIDDEN_OPERATIONS,
    READ_ONLY_ALLOWLIST,
    ReadOnlyViolation,
    assert_read_only,
    is_read_operation,
)


def test_pilot_forbidden_set_includes_writes():
    for op in (
        "order.create",
        "refund.create",
        "payout.create",
        "payment.charge",
        "price.publish",
        "campaign.launch",
        "customer.message",
    ):
        assert op in PILOT_FORBIDDEN_OPERATIONS


def test_pilot_forbidden_raises():
    with pytest.raises(ReadOnlyViolation) as exc:
        assert_read_only("order.create")
    assert exc.value.operation == "order.create"


def test_read_operation_passes():
    assert_read_only("report.generate")  # not in the forbidden list → allowed
    assert_read_only("metrics.view")     # not in the forbidden list → allowed


def test_read_allowlist():
    for op in (
        "shopify.orders.read",
        "shopify.products.read",
        "shopify.inventory.read",
        "shopify.shipping.read",
    ):
        assert op in READ_ONLY_ALLOWLIST
        assert is_read_operation(op)


def test_unknown_operation_is_not_in_allowlist():
    """A read operation MUST be positively identified as a read; the default
    is not 'allow everything not in the forbidden list'."""
    assert not is_read_operation("order.create")
    assert not is_read_operation("shopify.orders.create")
    assert not is_read_operation("report.generate")
