"""
test_sea_audit_chain.py — spec L252-253 SHA-256 hash chain (HR_04).

The chain links each event to the previous one. Tampering with any event
breaks verification.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone

from core.sea.audit_chain import (
    GENESIS_HASH,
    ALL_EVENTS,
    canonical_event_bytes,
    compute_event_hash,
    verify_chain,
)


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


def _event(event_type: str, message: str, ts: datetime, prev_hash: str) -> dict:
    """Build an event dict in the same shape as record_audit writes."""
    event_bytes = canonical_event_bytes(
        event_type=event_type,
        message=message,
        metadata={"k": "v"},
        object_type=None,
        object_id=None,
        created_at=ts,
    )
    return {
        "event_type": event_type,
        "message": message,
        "prev_hash": prev_hash,
        "event_hash": compute_event_hash(prev_hash, event_bytes),
        "event_bytes": event_bytes,
    }


def test_genesis_hash_is_empty():
    assert GENESIS_HASH == ""


def test_chain_of_three_verifies():
    e1 = _event(ALL_EVENTS[0], "msg1", NOW, GENESIS_HASH)
    e2 = _event(ALL_EVENTS[1], "msg2", NOW, e1["event_hash"])
    e3 = _event(ALL_EVENTS[2], "msg3", NOW, e2["event_hash"])
    ok, bad = verify_chain([e1, e2, e3])
    assert ok is True
    assert bad is None


def test_tampered_event_breaks_verification():
    e1 = _event(ALL_EVENTS[0], "msg1", NOW, GENESIS_HASH)
    e2 = _event(ALL_EVENTS[1], "msg2", NOW, e1["event_hash"])
    e3 = _event(ALL_EVENTS[2], "msg3", NOW, e2["event_hash"])
    # Simulate tampering: an attacker rewrites e2's message AND its
    # event_bytes to match (so prev_hash and event_hash stay linked), but
    # the event_hash no longer matches what we'd recompute from the
    # canonical bytes — this is what an offline attack looks like.
    e2_bytes_tampered = canonical_event_bytes(
        event_type=ALL_EVENTS[1],
        message="TAMPERED",
        metadata={"k": "v"},
        object_type=None,
        object_id=None,
        created_at=NOW,
    )
    e2["event_bytes"] = e2_bytes_tampered
    # event_hash still has the original signature over the original bytes
    ok, bad = verify_chain([e1, e2, e3])
    assert ok is False
    assert bad == 1


def test_broken_link_breaks_verification():
    e1 = _event(ALL_EVENTS[0], "msg1", NOW, GENESIS_HASH)
    e2 = _event(ALL_EVENTS[1], "msg2", NOW, e1["event_hash"])
    e3 = _event(ALL_EVENTS[2], "msg3", NOW, e2["event_hash"])
    # break the link
    e3["prev_hash"] = "0" * 64
    ok, bad = verify_chain([e1, e2, e3])
    assert ok is False
    assert bad == 2


def test_all_28_events_present():
    """The audit event taxonomy has 28 entries (20 Phase 0 + 4 Phase 2
    diagnostic lifecycle + 4 Phase 4 agency write lifecycle)."""
    assert len(ALL_EVENTS) == 28
