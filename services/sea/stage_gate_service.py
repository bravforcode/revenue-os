"""
StageGate service. Spec L186-189: persisted `StageGate` record + 5-layer
enforcement (API, service, worker, CI script, deployment entrypoint).

This service owns the DB CRUD. The 5 layers call into it.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.core.sea.stage_gate import (
        StageGate,
        StageGateExpired,
        StageGateMissing,
        StageGateScopeDenied,
    )
    from revenue_os.models import StageGate as StageGateORM
except Exception:
    from core.sea.stage_gate import (
        StageGate,
        StageGateExpired,
        StageGateMissing,
        StageGateScopeDenied,
    )
    from models import StageGate as StageGateORM


def _orm_to_domain(row: StageGateORM) -> StageGate:
    return StageGate(
        stage=row.stage,
        build_id=row.build_id,
        approver_roles=tuple(row.approver_roles or ()),
        approved_at=row.approved_at,
        expires_at=row.expires_at,
        scope_allowlist=tuple(row.scope_allowlist or ()),
        created_by=row.created_by,
        is_active=row.is_active,
        revoked_at=row.revoked_at,
        revoked_reason=row.revoked_reason,
    )


async def get_active(db: AsyncSession, stage: int, now: datetime | None = None) -> StageGate:
    """Return the active, non-expired gate for the given stage. Raises
    StageGateMissing if no row exists, StageGateExpired if all rows are
    past expires_at."""
    if now is None:
        now = datetime.now(tz=UTC)
    stmt = (
        select(StageGateORM)
        .where(StageGateORM.stage == stage)
        .where(StageGateORM.is_active.is_(True))
        .where(StageGateORM.revoked_at.is_(None))
        .where(StageGateORM.expires_at > now)
        .order_by(StageGateORM.approved_at.desc())
        .limit(1)
    )
    result = await db.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None:
        # Either no record at all, or all are expired. Distinguish for the
        # caller. If any row exists for this stage, we know it's an expiry.
        any_stmt = select(StageGateORM).where(StageGateORM.stage == stage).limit(1)
        any_result = await db.execute(any_stmt)
        if any_result.scalar_one_or_none() is None:
            raise StageGateMissing(f"no StageGate record for stage {stage}")
        raise StageGateExpired(f"all StageGate records for stage {stage} are expired")
    return _orm_to_domain(row)


async def check_scope(db: AsyncSession, stage: int, scope: str, now: datetime | None = None) -> StageGate:
    """Convenience: get_active + verifies the scope is in the allowlist.

    Raises StageGateMissing, StageGateExpired, or StageGateScopeDenied.
    This is the call sites for the API and service layers."""
    gate = await get_active(db, stage, now=now)
    if not gate.allows(scope):
        raise StageGateScopeDenied(
            f"StageGate(stage={stage}, scope={scope!r}) is not in "
            f"the allowlist {list(gate.scope_allowlist)}"
        )
    return gate


async def create(
    db: AsyncSession,
    *,
    stage: int,
    build_id: str,
    approver_roles: Iterable[str],
    approved_at: datetime,
    expires_at: datetime,
    scope_allowlist: Iterable[str],
    created_by: str,
) -> StageGate:
    row = StageGateORM(
        stage=stage,
        build_id=build_id,
        approver_roles=list(approver_roles),
        approved_at=approved_at,
        expires_at=expires_at,
        scope_allowlist=list(scope_allowlist),
        created_by=created_by,
        is_active=True,
    )
    db.add(row)
    await db.flush()
    return _orm_to_domain(row)


async def revoke(
    db: AsyncSession,
    *,
    stage: int,
    reason: str,
    now: datetime | None = None,
) -> None:
    """Revoke all active gates for a stage."""
    if now is None:
        now = datetime.now(tz=UTC)
    stmt = (
        select(StageGateORM)
        .where(StageGateORM.stage == stage)
        .where(StageGateORM.is_active.is_(True))
    )
    result = await db.execute(stmt)
    for row in result.scalars():
        row.is_active = False
        row.revoked_at = now
        row.revoked_reason = reason
    await db.flush()
