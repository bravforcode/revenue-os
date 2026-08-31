"""
services/sea/outbox_fanout.py — Phase 5 transactional outbox fan-out for SEA.

The OutboxEvent model (models.py:outbox_events) is the existing
transactional outbox. Per HR-07, every business event that needs to
fan out to external systems MUST be written in the SAME DB transaction
as the business change. This module is the SEA write-side helper that
appends OutboxEvent rows for the 4 write events emitted by
services/sea/write_approvals.py:

  - write.requested
  - write.approved
  - write.rejected
  - write.executed

Phase 5 mock: a pure in-process subscriber list (callable registry)
so tests can assert what was published. A real implementation will
swap this for the existing process_outbox Celery task
(worker/tasks/process_outbox.py) once we wire the redis-streams
publisher to the SEA event types.

This module does NOT replace the audit chain (services/audit_helpers.py).
Both run in parallel: the audit chain is the human-readable ledger;
the outbox is the machine-to-machine event bus.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.models import OutboxEvent as OutboxEventORM
except Exception:  # non-pytest execution context
    from models import OutboxEvent as OutboxEventORM


_log = logging.getLogger(__name__)


# ── Subscriber registry (in-process mock) ──────────────────────────────


# A subscriber is any callable that accepts (event_type, payload) and
# returns None (or raises on permanent failure). Subscribers are
# registered at startup and called synchronously from publish_to_subscribers.
_subscribers: list[Callable[[str, dict], None]] = []
_subscriber_lock = threading.Lock()


def register_subscriber(fn: Callable[[str, dict], None]) -> None:
    """Add a subscriber. Idempotent (same fn registered twice = 1 entry)."""
    with _subscriber_lock:
        if fn not in _subscribers:
            _subscribers.append(fn)


def unregister_subscriber(fn: Callable[[str, dict], None]) -> None:
    """Remove a subscriber. Test helper."""
    with _subscriber_lock:
        try:
            _subscribers.remove(fn)
        except ValueError:
            pass


def reset_subscribers() -> None:
    """Drop all subscribers. Test helper."""
    with _subscriber_lock:
        _subscribers.clear()


def list_subscribers() -> list[Callable[[str, dict], None]]:
    """Snapshot of the current subscriber list (test helper)."""
    with _subscriber_lock:
        return list(_subscribers)


def publish_to_subscribers(event_type: str, payload: dict) -> None:
    """Synchronous fan-out to all in-process subscribers.

    The mock implementation runs each subscriber in the calling thread.
    A real implementation will hand the event to a Celery task or a
    Redis Stream publisher (HR-07); the subscribers themselves are
    not expected to be fast.
    """
    with _subscriber_lock:
        snapshot = list(_subscribers)
    for fn in snapshot:
        try:
            fn(event_type, payload)
        except Exception as exc:
            # Subscribers must not fail the outbox write. Log + continue.
            _log.warning("subscriber %r failed for %s: %s", fn, event_type, exc)


# ── OutboxEvent writers (transactional, per HR-07) ─────────────────────


SEA_WRITE_AGGREGATE_TYPE = "sea.write_approval"
SEA_WRITE_EVENTS: frozenset[str] = frozenset({
    "write.requested",
    "write.approved",
    "write.rejected",
    "write.executed",
})


async def publish_sea_write_event(
    db: AsyncSession,
    *,
    event_type: str,
    aggregate_id: str,
    tenant_id: str,
    payload: dict[str, Any],
) -> OutboxEventORM:
    """Insert an OutboxEvent row for a SEA write lifecycle event.

    The row is appended to the same DB session as the business
    change (WriteApproval / WriteRequest); the caller is responsible
    for committing. The OutboxEvent.id is recorded by the audit
    chain so the same UUID appears in both ledgers (cross-link).

    Returns the freshly-flushed ORM row.
    """
    if event_type not in SEA_WRITE_EVENTS:
        raise ValueError(
            f"event_type {event_type!r} is not a SEA write event; "
            f"valid types: {sorted(SEA_WRITE_EVENTS)}"
        )
    full_payload = {
        "tenant_id": tenant_id,
        "event_type": event_type,
        "emitted_at": datetime.now(tz=timezone.utc).isoformat(),
        **payload,
    }
    row = OutboxEventORM(
        aggregate_type=SEA_WRITE_AGGREGATE_TYPE,
        aggregate_id=aggregate_id,
        event_type=event_type,
        payload=full_payload,
    )
    db.add(row)
    await db.flush()
    return row


async def list_sea_write_events(
    db: AsyncSession,
    *,
    tenant_id: str,
    limit: int = 100,
) -> list[OutboxEventORM]:
    """Return the most recent SEA write events for a tenant (any
    aggregate_id). Used by the dashboard to show the event log."""
    stmt = (
        select(OutboxEventORM)
        .where(OutboxEventORM.aggregate_type == SEA_WRITE_AGGREGATE_TYPE)
        .where(OutboxEventORM.payload["tenant_id"].astext == tenant_id)
        .order_by(OutboxEventORM.id.desc())
        .limit(limit)
    )
    rows = (await db.execute(stmt)).scalars().all()
    return list(rows)


__all__ = [
    "SEA_WRITE_AGGREGATE_TYPE",
    "SEA_WRITE_EVENTS",
    "register_subscriber",
    "unregister_subscriber",
    "reset_subscribers",
    "list_subscribers",
    "publish_to_subscribers",
    "publish_sea_write_event",
    "list_sea_write_events",
]
