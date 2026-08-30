"""
Audit event taxonomy + SHA-256 hash chain helpers. Spec L289-291 + L210-238.

This module is the single source of truth for audit event names referenced by
Phase 0+ code. Tests/test_sea_audit_event_names.py asserts every event is
referenced by at least one service and vice versa (no dead events).

The SHA-256 hash chain implements spec L252-253:
  event_hash = SHA256(canonical_json(event) + prev_hash)
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Final

# ── Audit event names (spec L289-291 + spec P0-NEW additions) ──────────────
RECOMMENDATION_CREATED: Final[str] = "recommendation.created"
APPROVAL_REQUESTED: Final[str] = "approval.requested"
APPROVAL_GRANTED: Final[str] = "approval.granted"
APPROVAL_EXPIRED: Final[str] = "approval.expired"
ACTION_COMPLETED: Final[str] = "action.completed"
ACTION_REJECTED: Final[str] = "action.rejected"
ACTION_ROLLED_BACK: Final[str] = "action.rolled_back"

IMPORT_BATCH_STARTED: Final[str] = "import.batch_started"
IMPORT_BATCH_COMPLETED: Final[str] = "import.batch_completed"
IMPORT_REJECTED: Final[str] = "import.rejected"  # P0-NEW-3

ATTRIBUTION_REJECTED: Final[str] = "attribution.rejected"  # P0-NEW-1
LATE_ATTRIBUTION_FLAGGED: Final[str] = "late_attribution.flagged"  # P0-NEW-1

PII_ACCESSED: Final[str] = "pii.accessed"  # P0-NEW-2
PII_EXPORTED: Final[str] = "pii.exported"  # P0-NEW-2
PII_PURGED: Final[str] = "pii.purged"  # P0-NEW-2

PRICING_MARGIN_COMPUTED: Final[str] = "pricing.margin_computed"
PRICING_KILL_SIGNAL: Final[str] = "pricing.kill_signal"

STAGE_GATE_APPROVED: Final[str] = "stage_gate.approved"
STAGE_GATE_EXPIRED: Final[str] = "stage_gate.expired"
IDEMPOTENCY_COLLISION: Final[str] = "idempotency.collision"  # P0-NEW-3

# Phase 2: diagnostic lifecycle events
DIAGNOSTIC_QUEUED: Final[str] = "diagnostic.queued"
DIAGNOSTIC_STARTED: Final[str] = "diagnostic.started"
DIAGNOSTIC_COMPLETED: Final[str] = "diagnostic.completed"
DIAGNOSTIC_FAILED: Final[str] = "diagnostic.failed"

# Phase 4: agency write lifecycle events
WRITE_REQUESTED: Final[str] = "write.requested"
WRITE_APPROVED: Final[str] = "write.approved"
WRITE_REJECTED: Final[str] = "write.rejected"
WRITE_EXECUTED: Final[str] = "write.executed"

# Single registry so the test that checks "every event is used by at least one
# service" can iterate.
ALL_EVENTS: Final[tuple[str, ...]] = (
    RECOMMENDATION_CREATED,
    APPROVAL_REQUESTED,
    APPROVAL_GRANTED,
    APPROVAL_EXPIRED,
    ACTION_COMPLETED,
    ACTION_REJECTED,
    ACTION_ROLLED_BACK,
    IMPORT_BATCH_STARTED,
    IMPORT_BATCH_COMPLETED,
    IMPORT_REJECTED,
    ATTRIBUTION_REJECTED,
    LATE_ATTRIBUTION_FLAGGED,
    PII_ACCESSED,
    PII_EXPORTED,
    PII_PURGED,
    PRICING_MARGIN_COMPUTED,
    PRICING_KILL_SIGNAL,
    STAGE_GATE_APPROVED,
    STAGE_GATE_EXPIRED,
    IDEMPOTENCY_COLLISION,
    DIAGNOSTIC_QUEUED,
    DIAGNOSTIC_STARTED,
    DIAGNOSTIC_COMPLETED,
    DIAGNOSTIC_FAILED,
    WRITE_REQUESTED,
    WRITE_APPROVED,
    WRITE_REJECTED,
    WRITE_EXECUTED,
)


# ── Hash chain helpers (spec L252-253) ─────────────────────────────────────
GENESIS_HASH: Final[str] = ""  # spec: empty string is the prev_hash of the first event


def canonical_event_bytes(
    *,
    event_type: str,
    message: str,
    metadata: dict[str, Any] | None,
    object_type: str | None,
    object_id: str | None,
    created_at: datetime,
) -> bytes:
    """Serialize an audit event in a canonical byte form. JSON with
    sort_keys=True + separators=(",", ":") + ensure_ascii=False gives a
    deterministic encoding for hashing."""
    payload = {
        "event_type": event_type,
        "message": message,
        "metadata": metadata or {},
        "object_type": object_type,
        "object_id": object_id,
        "created_at": created_at.isoformat(),
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")


def compute_event_hash(
    prev_hash: str,
    event_bytes: bytes,
) -> str:
    """Spec L252-253: event_hash = SHA256(canonical_event_bytes + prev_hash).
    The result is a hex digest."""
    h = hashlib.sha256()
    h.update(event_bytes)
    h.update(prev_hash.encode("utf-8"))
    return h.hexdigest()


def verify_chain(events: list[dict]) -> tuple[bool, str | None]:
    """Verify a chain of events in order. Returns (ok, first_bad_index_or_None).

    Each event dict must have: event_hash, prev_hash, event_bytes (the
    canonical bytes used to hash). Or, alternatively, the canonical fields
    needed to recompute event_bytes.
    """
    prev = GENESIS_HASH
    for i, ev in enumerate(events):
        if ev.get("prev_hash") != prev:
            return False, i
        if ev.get("event_hash") != compute_event_hash(prev, ev["event_bytes"]):
            return False, i
        prev = ev["event_hash"]
    return True, None
