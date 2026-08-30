"""
api/sea/diagnostics.py — Phase 3 paid-diagnostic API surface.

Endpoints:
  - POST /api/sea/diagnostics          -> enqueue a diagnostic
  - GET  /api/sea/diagnostics/{id}     -> status + result

Phase 3 (this commit): pure code, no real OAuth, no live payments.
The dependency `get_sea_tenant` returns a stubbed tenant (Phase 3
internal proof) and is replaced in Phase 4 with `get_current_user` +
`get_current_tenant` once real auth is wired.

StageGate enforcement (spec L186-189): every endpoint is gated by
`require_stage_gate(stage=2)` (read-only pilot). Layer 1 of the 3-layer
defense (spec L266-269). Layers 2 + 3 are in services and DB role.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.core.sea.audit_chain import (
        DIAGNOSTIC_QUEUED,
    )
    from revenue_os.core.sea.stage_gate import (
        StageGateMissing,
        StageGateExpired,
        StageGateScopeDenied,
    )
    from revenue_os.db import get_db
    from revenue_os.schemas_pkg.sea_proof_to_profit import Decision
    from revenue_os.services.audit_helpers import record_audit
    from revenue_os.services.sea.diagnostic_queue import (
        DiagnosticQueue,
        EnqueueResult,
    )
except Exception:
    from core.sea.audit_chain import DIAGNOSTIC_QUEUED
    from core.sea.stage_gate import (
        StageGateMissing,
        StageGateExpired,
        StageGateScopeDenied,
    )
    from db import get_db
    from schemas_pkg.sea_proof_to_profit import Decision
    from services.audit_helpers import record_audit
    from services.sea.diagnostic_queue import (
        DiagnosticQueue,
        EnqueueResult,
    )


router = APIRouter(prefix="/api/sea/diagnostics", tags=["sea-diagnostics"])


# ── Phase 3 stub: tenant resolution ──────────────────────────────────────


async def get_sea_tenant() -> dict:
    """Phase 3 stub. Returns a single hardcoded tenant so the API surface
    is testable without real OAuth. Phase 4+ replaces with
    `get_current_user` from api/deps.py."""
    return {
        "tenant_id": "t-internal-proof",
        "tenant_name": "Internal Proof Tenant",
        "plan": "internal",
    }


# ── StageGate dependency (Layer 1) ────────────────────────────────────────


async def require_stage_gate_2(
    db: AsyncSession = Depends(get_db),
) -> None:
    """Layer 1: API guard. The endpoint cannot serve traffic without an
    active StageGate(stage=2). Layer 2 (service) and Layer 3 (DB role) are
    enforced separately."""
    from revenue_os.services.sea.stage_gate_service import get_active

    try:
        await get_active(db, stage=2)
    except StageGateMissing as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except StageGateExpired as exc:
        raise HTTPException(status_code=503, detail=str(exc))


# ── Schemas ───────────────────────────────────────────────────────────────


class DiagnosticEnqueueRequest(BaseModel):
    """Request body for POST /api/sea/diagnostics."""
    source_system: str = Field(default="synthetic", max_length=64)
    external_order_key: str = Field(min_length=1, max_length=128)
    rows: list[dict] = Field(default_factory=list)
    schema_version: str = Field(default="v1", max_length=32)


class DiagnosticEnqueueResponse(BaseModel):
    accepted: bool
    batch_id: str
    idempotency_key: str
    reason: str = ""
    duplicate: bool = False


class DiagnosticStatusResponse(BaseModel):
    batch_id: str
    status: str  # pending | completed | already_completed
    margin_thb: Optional[str] = None
    margin_pct: Optional[str] = None
    kill_signal: bool = False
    decision: Optional[str] = None  # go | pause | gather_data | blocked


# ── Module-level singleton (Phase 3 in-process) ──────────────────────────


_queue_singleton: Optional[DiagnosticQueue] = None


def get_queue() -> DiagnosticQueue:
    """Return the process-local DiagnosticQueue. Phase 4+ replaces with a
    Redis-backed queue (per KNOWN_DEBT.md)."""
    global _queue_singleton
    if _queue_singleton is None:
        _queue_singleton = DiagnosticQueue()
    return _queue_singleton


# ── Endpoints ────────────────────────────────────────────────────────────


@router.post(
    "",
    response_model=DiagnosticEnqueueResponse,
    status_code=201,
)
async def enqueue_diagnostic(
    body: DiagnosticEnqueueRequest,
    db: AsyncSession = Depends(get_db),
    tenant: dict = Depends(get_sea_tenant),
    _gate: None = Depends(require_stage_gate_2),
) -> DiagnosticEnqueueResponse:
    """Enqueue a paid diagnostic. Idempotent: same external_order_key + same
    content returns the existing batch (duplicate=True)."""
    result = await get_queue().enqueue(
        db,
        tenant_id=tenant["tenant_id"],
        source_system=body.source_system,
        external_order_key=body.external_order_key,
        rows=body.rows,
        schema_version=body.schema_version,
    )
    if not result.accepted:
        # Hard stop: kill switch active. 409 Conflict is the right status
        # for "your request is well-formed but we refuse to process it".
        raise HTTPException(
            status_code=409,
            detail={
                "reason": result.reason,
                "idempotency_key": result.idempotency_key,
            },
        )
    return DiagnosticEnqueueResponse(
        accepted=result.accepted,
        batch_id=result.batch_id,
        idempotency_key=result.idempotency_key,
        reason=result.reason,
        duplicate=result.duplicate,
    )


@router.get(
    "/{batch_id}",
    response_model=DiagnosticStatusResponse,
)
async def get_diagnostic_status(
    batch_id: str = Path(..., min_length=36, max_length=36),
    db: AsyncSession = Depends(get_db),
    _gate: None = Depends(require_stage_gate_2),
) -> DiagnosticStatusResponse:
    """Return the current status of a diagnostic batch. Read-only."""
    from revenue_os.models import ImportBatch
    from sqlalchemy import select

    try:
        bid = uuid.UUID(batch_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="invalid batch_id (not a UUID)")

    stmt = select(ImportBatch).where(ImportBatch.id == bid)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="batch_id not found")
    return DiagnosticStatusResponse(
        batch_id=str(row.id),
        status=row.status,
    )
