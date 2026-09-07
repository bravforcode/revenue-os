"""
audit_helpers.py — single emit point for audit events.

Every service that needs to record an audit event calls `record_audit`.
The helper computes the SHA-256 hash chain (spec L252-253) and inserts the
row in the same transaction as the caller's work.

The hash chain:
  event_hash = SHA256(canonical_event_bytes + prev_hash)
  prev_hash  = the most recent event_hash in the global revenue_os_audit_logs chain

The GENESIS_HASH ("") is the prev_hash of the very first event.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import select, text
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

    Flush business rows before taking the PostgreSQL chain lock. Callers must
    likewise acquire any further business-row locks before their first audit
    event; this transaction-scoped lock remains held until commit or rollback.

    `now` supplies the desired timestamp. Append timestamps are UTC and strictly
    increase, including repeated supplied timestamps and clock regressions.
    """
    await db.flush()
    if db.get_bind().dialect.name == "postgresql":
        # A row lock alone cannot serialize an empty chain, nor refresh the
        # snapshot of a SELECT already waiting on the old chain tip.
        await db.execute(text("SELECT pg_advisory_xact_lock(74209135)"))

    prev_stmt = (
        select(AuditLog.event_hash, AuditLog.created_at)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(1)
        .with_for_update()
    )
    prev_result = await db.execute(prev_stmt)
    previous = prev_result.first()
    prev_hash = previous.event_hash if previous else GENESIS_HASH
    now = now or datetime.now(tz=UTC)
    now = now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)
    if previous:
        previous_time = previous.created_at
        if previous_time.tzinfo is None:
            previous_time = previous_time.replace(tzinfo=UTC)
        if now <= previous_time:
            now = previous_time + timedelta(microseconds=1)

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

