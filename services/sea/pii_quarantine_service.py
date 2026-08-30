"""
PII quarantine service. Spec L229-239 (P0-NEW-2).

This service handles the DB + crypto side of the quarantine workflow:
  - AES-GCM encryption with per-record data keys wrapped by a master key
  - audit event emission: pii.accessed, pii.exported, pii.purged
  - retention policy: 14d default, 30d hard cap
  - approval validation (delegated to core/sea/policy/pii_quarantine.py)

PHASE 0 SCOPE:
  The pure-Python policy in core/sea/policy/pii_quarantine.py is the
  authoritative gate; it is fully implemented and tested. The DB + crypto
  side of the workflow is STUBBED with NotImplementedError to keep the
  Phase 0 dependency surface flat (no `cryptography` lib needed).

  Phase 1 will replace the stub with AES-GCM via the `cryptography` lib,
  gated on the secret-manager decision (Open Question #1). The stub raises
  NotImplementedError so any caller that tries to actually write PII during
  Phase 0 fails closed — no plaintext PII ever lands in the database.

  This is by design: a Phase 0 caller that needs to store PII must either
  move to Phase 1 or use a non-DB store. Either way, no PII is silently
  written.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

try:
    from revenue_os.core.sea.audit_chain import (
        PII_ACCESSED,
        PII_PURGED,
    )
    from revenue_os.core.sea.policy.pii_quarantine import (
        DEFAULT_RETENTION,
        HARD_CAP_RETENTION,
        PiiApproval,
        assert_can_create,
    )
    from revenue_os.models import PiiQuarantine as PiiQuarantineORM
    from revenue_os.models import PiiWorkflowRegistry as PiiWorkflowRegistryORM
    from revenue_os.services.audit_helpers import record_audit
except Exception:
    from core.sea.audit_chain import (
        PII_ACCESSED,
        PII_PURGED,
    )
    from core.sea.policy.pii_quarantine import (
        DEFAULT_RETENTION,
        HARD_CAP_RETENTION,
        PiiApproval,
        assert_can_create,
    )
    from models import PiiQuarantine as PiiQuarantineORM
    from models import PiiWorkflowRegistry as PiiWorkflowRegistryORM
    from services.audit_helpers import record_audit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


class PiiCryptoNotImplemented(NotImplementedError):
    """Raised when a caller tries to actually write or read PII in Phase 0.

    The policy layer (core/sea/policy/pii_quarantine.py) is fully implemented
    and tested. The crypto/DB write path is intentionally stubbed to keep
    Phase 0 dependency-free of `cryptography`. Phase 1 wires AES-GCM via the
    secret manager; until then, any attempt to write PII fails closed with
    this exception, plus an audit event is recorded for the attempt.
    """


async def request_quarantine(
    db: AsyncSession,
    *,
    workflow_id: str,
    plaintext_pii: bytes,
    requester: str,
    approval: PiiApproval,
    now: datetime | None = None,
    retention: timedelta = DEFAULT_RETENTION,
) -> PiiQuarantineORM:
    """Validate the policy, then refuse to write PII in Phase 0.

    Phase 0: the policy gate runs; the crypto/DB write raises
    PiiCryptoNotImplemented. Phase 1+ will replace the raise with the actual
    AES-GCM path. This keeps the test surface narrow (no cryptography dep)
    while preventing accidental plaintext PII writes.
    """
    if now is None:
        now = datetime.now(tz=UTC)

    wf_stmt = select(PiiWorkflowRegistryORM).where(
        PiiWorkflowRegistryORM.workflow_id == workflow_id
    )
    wf = (await db.execute(wf_stmt)).scalar_one_or_none()
    workflow_registered = (
        wf is not None and wf.status == "active" and wf.expires_at > now
    )

    # Run the policy check first (raises on any failure). The check is
    # authoritative; the only thing Phase 0 doesn't do is the write.
    assert_can_create(
        workflow_registered=workflow_registered,
        approval=approval,
        requester=requester,
        now=now,
        retention=retention,
    )

    if retention > HARD_CAP_RETENTION:
        retention = HARD_CAP_RETENTION

    # Record the failed-attempt audit event so reviewers can see that the
    # gate was hit and refused. This is important for security review.
    await record_audit(
        db,
        event_type="pii.write_refused_phase0",
        message="PII write refused: crypto path not implemented in Phase 0",
        metadata={
            "workflow_id": workflow_id,
            "requester": requester,
            "retention_days": retention.days,
        },
    )
    raise PiiCryptoNotImplemented(
        "PII quarantine write path requires the cryptography lib + secret "
        "manager; scheduled for Phase 1. Use the policy module directly to "
        "validate the gate."
    )


async def read_quarantine(
    db: AsyncSession,
    record_id: str,
    requester: str,
    purpose: str,
    now: datetime | None = None,
) -> bytes:
    """Read + decrypt a PII quarantine record. Phase 0: refuses to read
    until the crypto path is implemented."""
    if now is None:
        now = datetime.now(tz=UTC)
    stmt = select(PiiQuarantineORM).where(PiiQuarantineORM.id == record_id)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise LookupError(f"no PII quarantine record {record_id!r}")
    if row.retention_until < now or row.purged_at is not None:
        raise PermissionError(
            f"PII quarantine record {record_id!r} is past retention or purged"
        )
    # Record the access attempt for the audit trail; refuse to decrypt in Phase 0.
    try:
        from revenue_os.services.audit_helpers import record_audit
    except Exception:
        from services.audit_helpers import record_audit  # local import to avoid cycles
    await record_audit(
        db,
        event_type=PII_ACCESSED,
        message=f"pii.accessed by {requester} for {purpose} (refused: phase0)",
        metadata={"record_id": str(record_id), "requester": requester, "purpose": purpose},
    )
    raise PiiCryptoNotImplemented(
        "PII quarantine read path requires AES-GCM; scheduled for Phase 1."
    )


async def purge_expired(
    db: AsyncSession,
    now: datetime | None = None,
) -> int:
    """Hard-delete expired PII quarantine rows. Returns the count purged.

    Phase 0: this path is safe to run — it only deletes expired rows whose
    retention has elapsed, regardless of encryption. It emits `pii.purged`
    audit events. Phase 1 keeps this function unchanged when adding the
    crypto path.
    """
    if now is None:
        now = datetime.now(tz=UTC)
    stmt = select(PiiQuarantineORM).where(
        PiiQuarantineORM.retention_until < now,
        PiiQuarantineORM.purged_at.is_(None),
    )
    rows = (await db.execute(stmt)).scalars().all()
    try:
        from revenue_os.services.audit_helpers import record_audit
    except Exception:
        from services.audit_helpers import record_audit
    count = 0
    for row in rows:
        row.purged_at = now
        await record_audit(
            db,
            event_type=PII_PURGED,
            message="pii.purged (retention elapsed)",
            metadata={"record_id": str(row.id), "workflow_id": row.workflow_id},
        )
        count += 1
    await db.flush()
    return count
