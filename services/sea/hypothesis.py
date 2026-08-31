"""
services/sea/hypothesis.py — Phase 5 HypothesisRecord bridge + service layer.

The HypothesisLedger ORM (models.py:revenue_os_hypotheses) is the
storage; HypothesisRecord (schemas_pkg/sea_proof_to_profit.py) is the
Pydantic schema. This module wires the two together so callers can
work with the type-safe schema without manually copying fields.

Phase 5 service surface:
  - to_record(orm)       -> Pydantic HypothesisRecord
  - from_record(record)  -> dict ready for ORM constructor
  - create_hypothesis()  -> insert a new open hypothesis
  - update_status()      -> close/revise a hypothesis
  - attach_evidence()    -> append a reference id (audit-style)
  - get_hypothesis()     -> fetch by id (returns Pydantic)

The `status` field is a small enum (open | pass | fail | revise);
the bridge validates it at the Pydantic layer.
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.models import HypothesisLedger as HypothesisLedgerORM
    from revenue_os.schemas_pkg.sea_proof_to_profit import HypothesisRecord
except Exception:  # non-pytest execution context
    from models import HypothesisLedger as HypothesisLedgerORM
    from schemas_pkg.sea_proof_to_profit import HypothesisRecord


VALID_STATUSES: frozenset[str] = frozenset({"open", "pass", "fail", "revise"})


class HypothesisError(Exception):
    """Base for hypothesis service errors."""


class InvalidStatusError(HypothesisError):
    """The status string is not one of the four valid values."""


def to_record(orm: HypothesisLedgerORM) -> HypothesisRecord:
    """ORM -> Pydantic. Safe to call on a fresh row or a refreshed one."""
    return HypothesisRecord(
        claim=orm.claim,
        prior=Decimal(str(orm.prior)),
        test=orm.test,
        metric_key=orm.metric_key,
        pass_threshold=Decimal(str(orm.pass_threshold)),
        owner=orm.owner,
        status=orm.status,
        opened_at=orm.opened_at,
        closed_at=orm.closed_at,
        evidence_refs=list(orm.evidence_refs or []),
    )


def from_record(record: HypothesisRecord) -> dict:
    """Pydantic -> kwargs dict for ORM constructor (id omitted, default uuid4)."""
    return {
        "claim": record.claim,
        "prior": record.prior,
        "test": record.test,
        "metric_key": record.metric_key,
        "pass_threshold": record.pass_threshold,
        "owner": record.owner,
        "status": record.status,
        "opened_at": record.opened_at,
        "closed_at": record.closed_at,
        "evidence_refs": list(record.evidence_refs or []),
    }


async def create_hypothesis(
    db: AsyncSession,
    record: HypothesisRecord,
) -> HypothesisLedgerORM:
    """Insert a new hypothesis. Validates the status field."""
    if record.status not in VALID_STATUSES:
        raise InvalidStatusError(
            f"status must be one of {sorted(VALID_STATUSES)}, got {record.status!r}"
        )
    orm = HypothesisLedgerORM(**from_record(record))
    db.add(orm)
    await db.flush()
    return orm


async def update_status(
    db: AsyncSession,
    hypothesis_id: UUID,
    *,
    new_status: str,
    now: Optional[datetime] = None,
) -> HypothesisLedgerORM:
    """Update the status field. Closes the hypothesis (sets closed_at)
    if new_status != 'open'."""
    if new_status not in VALID_STATUSES:
        raise InvalidStatusError(
            f"status must be one of {sorted(VALID_STATUSES)}, got {new_status!r}"
        )
    if now is None:
        now = datetime.now(tz=timezone.utc)
    row = (await db.execute(
        select(HypothesisLedgerORM).where(HypothesisLedgerORM.id == hypothesis_id)
    )).scalar_one_or_none()
    if row is None:
        raise HypothesisError(f"hypothesis {hypothesis_id} not found")
    row.status = new_status
    if new_status == "open":
        # Re-opening: clear the previous closed_at.
        row.closed_at = None
    elif row.closed_at is None:
        # First transition out of open: stamp the close time.
        row.closed_at = now
    await db.flush()
    return row


async def attach_evidence(
    db: AsyncSession,
    hypothesis_id: UUID,
    evidence_ref: str,
) -> HypothesisLedgerORM:
    """Append a single evidence reference id. Audit-style append."""
    row = (await db.execute(
        select(HypothesisLedgerORM).where(HypothesisLedgerORM.id == hypothesis_id)
    )).scalar_one_or_none()
    if row is None:
        raise HypothesisError(f"hypothesis {hypothesis_id} not found")
    refs = list(row.evidence_refs or [])
    if evidence_ref not in refs:
        refs.append(evidence_ref)
    row.evidence_refs = refs
    await db.flush()
    return row


async def get_hypothesis(
    db: AsyncSession,
    hypothesis_id: UUID,
) -> Optional[HypothesisRecord]:
    """Return the hypothesis as a Pydantic record (or None if missing)."""
    row = (await db.execute(
        select(HypothesisLedgerORM).where(HypothesisLedgerORM.id == hypothesis_id)
    )).scalar_one_or_none()
    if row is None:
        return None
    return to_record(row)


__all__ = [
    "VALID_STATUSES",
    "HypothesisError",
    "InvalidStatusError",
    "to_record",
    "from_record",
    "create_hypothesis",
    "update_status",
    "attach_evidence",
    "get_hypothesis",
]
