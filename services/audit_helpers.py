"""
audit_helpers.py — single emit point for audit events.

Every service that needs to record an audit event calls `record_audit`.
The helper computes the SHA-256 hash chain (spec L252-253) and inserts the
row in the same transaction as the caller's work.

The hash chain:
  event_hash = SHA256(canonical_event_bytes + prev_hash)
  prev_hash  = the most recent event_hash in revenue_os_audit_logs
               (within the same tenant scope if applicable)

The GENESIS_HASH ("") is the prev_hash of the very first event.
"""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.core.sea.audit_chain import (
        GENESIS_HASH,
        canonical_event_bytes,
        compute_event_hash,
    )
    from revenue_os.models import AuditLog
except Exception:
    from core.sea.audit_chain import (
        GENESIS_HASH,
        canonical_event_bytes,
        compute_event_hash,
    )
    from models import AuditLog


async def record_audit(
    db: AsyncSession,
    *,
    event_type: str,
    message: str,
    object_type: str | None = None,
    object_id: UUID | None = None,
    metadata: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> AuditLog:
    """Insert an audit event with the SHA-256 hash chain computed in the same
    transaction. Returns the persisted row.

    The `now` parameter exists so tests can pin a deterministic timestamp; in
    production we use a single timezone-aware UTC instant for the whole call.
    """
    if now is None:
        now = datetime.now(tz=UTC)

    # Find the prev_hash (most recent event_hash) using a row lock to keep
    # the chain consistent under concurrent inserts. The `with_for_update`
    # serializes any concurrent inserters in the same transaction.
    prev_stmt = (
        select(AuditLog.event_hash)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
        .with_for_update()
    )
    prev_result = await db.execute(prev_stmt)
    prev_hash = prev_result.scalar() or GENESIS_HASH

    event_bytes = canonical_event_bytes(
        event_type=event_type,
        message=message,
        metadata=metadata,
        object_type=object_type,
        object_id=str(object_id) if object_id else None,
        created_at=now,
    )
    event_hash = compute_event_hash(prev_hash, event_bytes)

    row = AuditLog(
        id=uuid4(),
        event_type=event_type,
        object_type=object_type,
        object_id=object_id,
        message=message,
        metadata_=metadata or {},
        created_at=now,
        prev_hash=prev_hash,
        event_hash=event_hash,
    )
    db.add(row)
    await db.flush()
    return row

