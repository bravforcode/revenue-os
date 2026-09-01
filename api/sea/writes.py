"""
api/sea/writes.py — Phase 4 agency write endpoints (mocks only).

Endpoints:
  - POST /api/sea/writes/preflight   -> create 2-person approval, return approval_id
  - POST /api/sea/writes/execute     -> consume approval, fire mocked write
  - GET  /api/sea/writes/{approval_id} -> status

The agency write flow is a 2-step handshake:
  1. preflight: tenant_owner POSTs the action + payload + approver_1 +
     approver_2. Service validates (action in allowlist, two-person rule),
     persists WriteApproval (24h expiry), returns the approval_id.
  2. execute: tenant_owner POSTs the approval_id. Service atomically
     consumes the approval, fires the (mocked) write, records the
     WriteRequest.

Phase 4: writes are MOCKED. The execute endpoint returns success
without touching Shopify. Phase 5+ replaces the mock with the real
SeaShopifyClient.

Defense layers (spec L266-269):
  - Layer 1 (API guard): require_stage_gate_2 (503 if no gate)
  - Layer 2 (service guard): services/sea/write_scopes.py:assert_writable
  - Layer 3 (DB role): deferred per Phase 3 answers
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.db import get_db
    from revenue_os.services.sea.write_approvals import (
        ApprovalActionMismatch,
        ApprovalConsumed,
        ApprovalExpired,
        ApprovalMissing,
        consume_approval_for_tenant,
        create_approval,
        mark_executed,
        record_request,
    )
except Exception:
    from db import get_db
    from services.sea.write_approvals import (
        ApprovalActionMismatch,
        ApprovalConsumed,
        ApprovalExpired,
        ApprovalMissing,
        consume_approval_for_tenant,
        create_approval,
        mark_executed,
        record_request,
    )

# Reuse the StageGate guard from diagnostics.py (Layer 1)
from api.sea.diagnostics import get_sea_tenant, require_stage_gate_2  # noqa: E402

# Note: the writes router is mounted under "/api/sea" by api/main.py
# (see app.include_router). We deliberately do NOT set a prefix here so
# the effective path is /api/sea/writes/... and NOT
# /api/sea/api/sea/writes/... (the previous version had this bug).
router = APIRouter(prefix="/writes", tags=["sea-writes"])


# ── Schemas ───────────────────────────────────────────────────────────────


class WritePreflightRequest(BaseModel):
    action: str = Field(min_length=1, max_length=64)
    payload: dict = Field(default_factory=dict)
    approver_1: str = Field(min_length=1, max_length=64)
    approver_2: str = Field(min_length=1, max_length=64)


class WritePreflightResponse(BaseModel):
    approval_id: str
    action: str
    expires_at: str  # ISO 8601 UTC
    approver_1: str
    approver_2: str


class WriteExecuteRequest(BaseModel):
    approval_id: str = Field(min_length=1, max_length=64)


class WriteExecuteResponse(BaseModel):
    approval_id: str
    request_id: str
    action: str
    status: str  # executed | rejected | failed
    result: dict | None = None
    rejected_reason: str | None = None


# ── Endpoints ────────────────────────────────────────────────────────────


@router.post(
    "/preflight",
    response_model=WritePreflightResponse,
    status_code=201,
)
async def preflight_approval(
    body: WritePreflightRequest,
    db: AsyncSession = Depends(get_db),
    tenant: dict = Depends(get_sea_tenant),
    _gate: None = Depends(require_stage_gate_2),
) -> WritePreflightResponse:
    """Create a two-person approval nonce. Returns the approval_id which
    the caller must present to /execute within 24h."""
    try:
        row = await create_approval(
            db,
            tenant_id=tenant["tenant_id"],
            requester=tenant["tenant_id"],  # Phase 4 stub; real auth sets requester
            approver_1=body.approver_1,
            approver_2=body.approver_2,
            action=body.action,
            payload=body.payload,
        )
    except Exception as exc:
        # Self-approve / invalid approver pair / non-allowlist action
        raise HTTPException(
            status_code=400,
            detail={"reason": str(exc)},
        ) from exc
    return WritePreflightResponse(
        approval_id=row.approval_id,
        action=row.action,
        expires_at=row.expires_at.isoformat(),
        approver_1=row.approver_1,
        approver_2=row.approver_2,
    )


@router.post(
    "/execute",
    response_model=WriteExecuteResponse,
)
async def execute_approved_write(
    body: WriteExecuteRequest,
    db: AsyncSession = Depends(get_db),
    tenant: dict = Depends(get_sea_tenant),
    _gate: None = Depends(require_stage_gate_2),
) -> WriteExecuteResponse:
    """Consume the approval and fire the (mocked) write. Returns the
    request_id for tracking."""
    # Bug #2 fix: tenant oracle prevention. We do NOT distinguish
    # "approval_id does not exist" (404) from "approval_id belongs to
    # another tenant" (403). Both return 404. The cross-tenant 403 was
    # a tenant-existence oracle for attackers who knew another tenant's
    # approval_id. The 32-char base64 nonce has 2^192 search space so
    # brute-force is irrelevant, but the hygiene principle applies: an
    # attacker's response time and code should not depend on whether a
    # given approval_id exists in a different tenant.
    #
    # Strategy: let consume_approval decide. It will raise ApprovalMissing
    # for both "no row" and "row belongs to other tenant" (the latter
    # via a wrapper layer that translates the tenant mismatch to
    # ApprovalMissing before the locked read).
    try:
        consumed = await consume_approval_for_tenant(
            db,
            approval_id=body.approval_id,
            tenant_id=tenant["tenant_id"],
            requester=tenant["tenant_id"],
        )
    except ApprovalMissing as exc:
        raise HTTPException(status_code=404, detail={"reason": str(exc)}) from exc
    except ApprovalConsumed as exc:
        raise HTTPException(status_code=409, detail={"reason": str(exc)}) from exc
    except ApprovalExpired as exc:
        raise HTTPException(status_code=410, detail={"reason": str(exc)}) from exc
    except ApprovalActionMismatch as exc:
        raise HTTPException(status_code=400, detail={"reason": str(exc)}) from exc
    action = consumed.action

    # Step 3: record the request + fire the mocked write
    request_row = await record_request(
        db,
        approval_id=consumed.approval_id,
        tenant_id=tenant["tenant_id"],
        action=action,
        requester=tenant["tenant_id"],
        status="pending",
    )

    # Phase 5+ audit: emit a write.executed event in the same
    # transaction as the consume. This makes the 2-person approval
    # action visible in the audit chain alongside the request
    # lifecycle event. The audit hash chain ensures tampering with
    # either row breaks verify_chain().
    from revenue_os.core.sea.audit_chain import (
        WRITE_EXECUTED as _WRITE_EXECUTED,
    )
    from revenue_os.services.audit_helpers import record_audit as _record_audit
    from revenue_os.services.sea.outbox_fanout import (
        publish_sea_write_event as _publish_sea,
    )
    await _record_audit(
        db,
        event_type=_WRITE_EXECUTED,
        message=(
            f"write.executed (audit pair): approval_id={consumed.approval_id} "
            f"action={action} tenant={tenant['tenant_id']}"
        ),
        metadata={
            "approval_id": consumed.approval_id,
            "action": action,
            "tenant_id": tenant["tenant_id"],
            "requester": tenant["tenant_id"],
            "approver_1": consumed.approver_1,
            "approver_2": consumed.approver_2,
            "approved_at": consumed.approved_at.isoformat()
                if consumed.approved_at else "",
            "consumed_at": consumed.consumed_at.isoformat()
                if consumed.consumed_at else "",
        },
    )
    await _publish_sea(
        db,
        event_type="write.executed",
        aggregate_id=consumed.approval_id,
        tenant_id=tenant["tenant_id"],
        payload={
            "approval_id": consumed.approval_id,
            "action": action,
            "approver_1": consumed.approver_1,
            "approver_2": consumed.approver_2,
            "request_id": str(request_row.id),
        },
    )

    # Phase 4: mocked execution result. Phase 5+ replaces with the real
    # SeaShopifyClient call (or whichever adapter).
    mocked_result = {
        "mocked": True,
        "action": action,
        "approval_id": consumed.approval_id,
        "phase": "4",
        "note": "Phase 4 mock; real adapter in Phase 5+",
    }
    await mark_executed(db, request_row, result=mocked_result)
    return WriteExecuteResponse(
        approval_id=consumed.approval_id,
        request_id=str(request_row.id),
        action=action,
        status="executed",
        result=mocked_result,
    )


@router.get(
    "/{approval_id}",
)
async def get_approval_status(
    approval_id: str = Path(..., min_length=1, max_length=64),
    db: AsyncSession = Depends(get_db),
    tenant: dict = Depends(get_sea_tenant),
    _gate: None = Depends(require_stage_gate_2),
) -> dict:
    """Return the current status of a write approval.

    Bug #2 fix: cross-tenant access returns 404 (same as unknown ID) to
    prevent a tenant-existence oracle."""
    from revenue_os.models import WriteApproval as WriteApprovalORM
    from sqlalchemy import select

    stmt = select(WriteApprovalORM).where(
        WriteApprovalORM.approval_id == approval_id,
        WriteApprovalORM.tenant_id == tenant["tenant_id"],
    )
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        # Either unknown ID or cross-tenant — same response.
        raise HTTPException(status_code=404, detail="approval_id not found")
    return {
        "approval_id": row.approval_id,
        "action": row.action,
        "status": row.status,
        "consumed_at": row.consumed_at.isoformat() if row.consumed_at else None,
        "expires_at": row.expires_at.isoformat(),
        "approver_1": row.approver_1,
        "approver_2": row.approver_2,
    }
