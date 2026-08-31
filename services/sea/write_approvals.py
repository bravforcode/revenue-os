"""
services/sea/write_approvals.py — nonce store for the agency write flow.

Spec L275-278: "Two-person approval for Stage 3: tenant_owner +
graxia_operator; expires after 24 hours; one-time-use nonce."

Phase 4 design:
  - preflight: validate the two-person rule + persist WriteApproval
    (24h expiry) + return approval_id
  - execute: atomic consume (consumed_at) + emit audit + record WriteRequest

The nonce store survives worker / API process restarts (DB-backed).
A single approval_id is consumed exactly once (SELECT ... FOR UPDATE
+ consumed_at guard).
"""
from __future__ import annotations

import secrets
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.core.sea.audit_chain import (
        WRITE_APPROVED,
        WRITE_EXECUTED,
        WRITE_REJECTED,
        WRITE_REQUESTED,
    )
    from revenue_os.core.sea.policy.approval import (
        STAGE_3_APPROVER_ROLES,
        STAGE_3_WRITE_APPROVAL_EXPIRY,
        TwoPersonApproval,
    )
    from revenue_os.core.sea.stage_gate import (
        STAGE_3_WRITE_ALLOWLIST,
    )
    from revenue_os.models import WriteApproval as WriteApprovalORM
    from revenue_os.models import WriteRequest as WriteRequestORM
    from revenue_os.services.audit_helpers import record_audit
except Exception:
    from core.sea.audit_chain import (
        WRITE_APPROVED,
        WRITE_EXECUTED,
        WRITE_REJECTED,
        WRITE_REQUESTED,
    )
    from core.sea.policy.approval import (
        STAGE_3_APPROVER_ROLES,
        STAGE_3_WRITE_APPROVAL_EXPIRY,
        TwoPersonApproval,
    )
    from core.sea.stage_gate import (
        STAGE_3_WRITE_ALLOWLIST,
    )
    from models import WriteApproval as WriteApprovalORM
    from models import WriteRequest as WriteRequestORM
    from services.audit_helpers import record_audit


class ApprovalError(Exception):
    """Base for write approval errors."""


class ApprovalMissing(ApprovalError):
    """The approval_id is unknown."""


class ApprovalConsumed(ApprovalError):
    """The approval has already been used (single-use)."""


class ApprovalExpired(ApprovalError):
    """The approval window has elapsed (default 24h)."""


class ApprovalActionMismatch(ApprovalError):
    """The action in the request differs from the approved action."""


def _make_approval_id() -> str:
    """Cryptographically random URL-safe nonce, 32 chars."""
    return secrets.token_urlsafe(24)  # 24 bytes ~ 32 base64 chars


async def create_approval(
    db: AsyncSession,
    *,
    tenant_id: str,
    requester: str,
    approver_1: str,
    approver_2: str,
    action: str,
    payload: dict,
    now: datetime | None = None,
) -> WriteApprovalORM:
    """Validate the two-person rule, persist a WriteApproval row, return
    the row (with approval_id). Emits write.requested + write.approved.

    Validation (cheap to expensive):
      1. action is in STAGE_3_WRITE_ALLOWLIST (spec L275)
      2. two-person approval is valid (STAGE_3_APPROVER_ROLES, no self-approve)
    """
    if now is None:
        now = datetime.now(tz=UTC)
    if action not in STAGE_3_WRITE_ALLOWLIST:
        await record_audit(
            db,
            event_type=WRITE_REJECTED,
            message=f"write.rejected: action {action!r} not in allowlist",
            metadata={
                "action": action,
                "tenant_id": tenant_id,
                "reason": "action_not_in_allowlist",
            },
        )
        raise ApprovalError(
            f"action {action!r} not in STAGE_3_WRITE_ALLOWLIST "
            f"{sorted(STAGE_3_WRITE_ALLOWLIST)}"
        )

    # Build the approval; raises on self-approve / missing approver
    approval = TwoPersonApproval(
        approver_1=approver_1,
        approver_2=approver_2,
        approved_at=now,
        expires_at=now + STAGE_3_WRITE_APPROVAL_EXPIRY,
        requester=requester,
        role_pair=STAGE_3_APPROVER_ROLES,
    )

    approval_id = _make_approval_id()
    row = WriteApprovalORM(
        approval_id=approval_id,
        tenant_id=tenant_id,
        requester=requester,
        approver_1=approver_1,
        approver_2=approver_2,
        action=action,
        payload=payload,
        approved_at=approval.approved_at,
        expires_at=approval.expires_at,
        status="active",
    )
    db.add(row)
    await db.flush()

    await record_audit(
        db,
        event_type=WRITE_REQUESTED,
        message=f"write.requested: {action} for tenant={tenant_id}",
        metadata={
            "approval_id": approval_id,
            "action": action,
            "tenant_id": tenant_id,
            "requester": requester,
        },
    )
    await record_audit(
        db,
        event_type=WRITE_APPROVED,
        message=f"write.approved: {action} for tenant={tenant_id}",
        metadata={
            "approval_id": approval_id,
            "action": action,
            "approver_1": approver_1,
            "approver_2": approver_2,
            "expires_at": approval.expires_at.isoformat(),
        },
    )
    return row


async def consume_approval(
    db: AsyncSession,
    *,
    approval_id: str,
    action: str,
    requester: str,
    now: datetime | None = None,
) -> WriteApprovalORM:
    """Atomically consume a one-time approval. Returns the consumed row.

    Throws:
      - ApprovalMissing: unknown approval_id
      - ApprovalConsumed: already used (consumed_at IS NOT NULL)
      - ApprovalExpired: now >= expires_at
      - ApprovalActionMismatch: action != approved.action
    """
    if now is None:
        now = datetime.now(tz=UTC)

    # SELECT ... FOR UPDATE to serialize concurrent consumers
    stmt = (
        select(WriteApprovalORM)
        .where(WriteApprovalORM.approval_id == approval_id)
        .with_for_update()
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise ApprovalMissing(f"no WriteApproval with id {approval_id!r}")
    if row.consumed_at is not None:
        raise ApprovalConsumed(
            f"approval {approval_id!r} already consumed at {row.consumed_at.isoformat()}"
        )
    if row.expires_at <= now:
        raise ApprovalExpired(
            f"approval {approval_id!r} expired at {row.expires_at.isoformat()}"
        )
    if row.action != action:
        raise ApprovalActionMismatch(
            f"approval {approval_id!r} was for {row.action!r}, "
            f"request asked for {action!r}"
        )

    # Atomic consume
    row.consumed_at = now
    row.consumed_by_action = action
    row.status = "consumed"
    await db.flush()
    return row


async def consume_approval_for_tenant(
    db: AsyncSession,
    *,
    approval_id: str,
    tenant_id: str,
    requester: str,
    now: datetime | None = None,
) -> WriteApprovalORM:
    """Tenant-scoped atomic consume. Bug #2 fix + Bug #3 fix combined:
      - Single DB roundtrip (Bug #3): reads + locks the row in one query
        with the tenant predicate; no pre-SELECT.
      - Tenant oracle prevention (Bug #2): the WHERE clause includes
        ``tenant_id = :tenant_id``, so a row belonging to another tenant
        is indistinguishable from a non-existent row. Both raise
        ApprovalMissing with 404.
    """
    if now is None:
        now = datetime.now(tz=UTC)
    stmt = (
        select(WriteApprovalORM)
        .where(
            WriteApprovalORM.approval_id == approval_id,
            WriteApprovalORM.tenant_id == tenant_id,
        )
        .with_for_update()
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        # Unknown ID OR cross-tenant — same response.
        raise ApprovalMissing(f"no WriteApproval with id {approval_id!r}")
    if row.consumed_at is not None:
        raise ApprovalConsumed(
            f"approval {approval_id!r} already consumed at {row.consumed_at.isoformat()}"
        )
    if row.expires_at <= now:
        raise ApprovalExpired(
            f"approval {approval_id!r} expired at {row.expires_at.isoformat()}"
        )
    # Phase 5 hardening: the consume path also re-validates the role
    # pair stored at create time. Without this, a WriteApproval row
    # written by a different code path (e.g. a future direct DB
    # insert) could bypass the role check at consume time. Defense
    # in depth: the SAME TwoPersonApproval.assert_valid_for is used
    # here as in write_scopes.assert_writable (line 115).
    from revenue_os.core.sea.policy.approval import (
        STAGE_3_APPROVER_ROLES as _ROLES,
        TwoPersonApproval as _TPA,
    )
    _TPA(
        approver_1=row.approver_1,
        approver_2=row.approver_2,
        approved_at=row.approved_at,
        expires_at=row.expires_at,
        requester=row.requester,
        role_pair=_ROLES,
    ).assert_valid_for(_ROLES, now)
    row.consumed_at = now
    row.consumed_by_action = row.action
    row.status = "consumed"
    await db.flush()
    return row


async def record_request(
    db: AsyncSession,
    *,
    approval_id: str,
    tenant_id: str,
    action: str,
    requester: str,
    status: str = "pending",
    result: dict | None = None,
    rejected_reason: str | None = None,
) -> WriteRequestORM:
    """Record a WriteRequest row (the audit trail of an executed/attempted
    write). Phase 4 status='executed' when the write fires (or 'rejected'
    when the policy guard refuses)."""
    row = WriteRequestORM(
        approval_id=approval_id,
        tenant_id=tenant_id,
        action=action,
        status=status,
        result=result,
        rejected_reason=rejected_reason,
        requester=requester,
    )
    db.add(row)
    await db.flush()
    return row


async def mark_executed(
    db: AsyncSession,
    request_row: WriteRequestORM,
    result: dict,
    now: datetime | None = None,
) -> None:
    """Mark a request as executed and emit write.executed. Phase 4
    `result` is a placeholder; Phase 5+ will pass the real adapter
    response."""
    if now is None:
        now = datetime.now(tz=UTC)
    request_row.status = "executed"
    request_row.completed_at = now
    request_row.result = result
    await db.flush()
    await record_audit(
        db,
        event_type=WRITE_EXECUTED,
        message=f"write.executed: {request_row.action} for tenant={request_row.tenant_id}",
        metadata={
            "approval_id": request_row.approval_id,
            "action": request_row.action,
            "tenant_id": request_row.tenant_id,
            "result_keys": sorted(result.keys()) if isinstance(result, dict) else None,
        },
    )


__all__ = [
    "create_approval",
    "consume_approval",
    "record_request",
    "mark_executed",
    "ApprovalError",
    "ApprovalMissing",
    "ApprovalConsumed",
    "ApprovalExpired",
    "ApprovalActionMismatch",
]
