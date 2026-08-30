"""
test_sea_idempotency.py — spec L241-247 idempotency collision policy (HR_03).

Same key + different content = reject with idempotency_collision.
Same key + byte-identical content = return original (no exception).
Different key = independent (no exception).
"""
from __future__ import annotations

import pytest

from core.sea.idempotency import (
    IdempotencyCollision,
    assert_no_collision,
    build_batch_key,
    compute_batch_checksum,
)


def test_same_key_byte_identical_returns_original():
    rows = [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    key = build_batch_key("t1", "shopify", "orders", "batch-1", rows)
    # No previous → accept.
    assert_no_collision(key, rows, previous=None)
    # Same key + same content → accept (caller returns original).
    assert_no_collision(key, rows, previous=(key, rows))


def test_same_key_different_content_raises_collision():
    rows_a = [{"a": 1}]
    rows_b = [{"a": 2}]  # different
    key = build_batch_key("t1", "shopify", "orders", "batch-1", rows_a)
    with pytest.raises(IdempotencyCollision) as exc:
        assert_no_collision(key, rows_b, previous=(key, rows_a))
    assert "idempotency_collision" in str(exc.value)
    assert exc.value.key == key.as_str()


def test_different_key_is_independent():
    rows = [{"a": 1}]
    key_a = build_batch_key("t1", "shopify", "orders", "batch-A", rows)
    key_b = build_batch_key("t1", "shopify", "orders", "batch-B", rows)
    # different key → no collision concern, even if content same
    assert_no_collision(key_b, rows, previous=(key_a, rows))


def test_checksum_is_deterministic():
    rows = [{"x": 1, "y": [1, 2, 3]}]
    a = compute_batch_checksum(rows)
    b = compute_batch_checksum(rows)
    assert a == b
    assert len(a) == 64  # SHA-256 hex


def test_checksum_changes_with_content():
    a = compute_batch_checksum([{"x": 1}])
    b = compute_batch_checksum([{"x": 2}])
    assert a != b
