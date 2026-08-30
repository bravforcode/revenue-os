"""
Approval policy service — Phase 0 thin wrapper around core/sea/policy/approval.

The real approval flow reuses services/approval_service.py (existing). This
module just exposes the two-person policy check + a helper that the API layer
can call before granting a Stage 3 write.
"""
from __future__ import annotations

from datetime import datetime

from core.sea.policy.approval import (
    STAGE_3_APPROVER_ROLES,
    STAGE_3_WRITE_APPROVAL_EXPIRY,
    TwoPersonApproval,
    assert_can_approve_read_only_report,
)


def make_stage3_approval(
    *,
    approver_tenant_owner: str,
    approver_graxia_operator: str,
    requester: str,
    approved_at: datetime,
) -> TwoPersonApproval:
    """Spec L286-288: Stage 3 needs tenant_owner + graxia_operator, 24h expiry,
    no self-approve."""
    return TwoPersonApproval(
        approver_1=approver_tenant_owner,
        approver_2=approver_graxia_operator,
        approved_at=approved_at,
        expires_at=approved_at + STAGE_3_WRITE_APPROVAL_EXPIRY,
        requester=requester,
        role_pair=STAGE_3_APPROVER_ROLES,
    )


__all__ = [
    "STAGE_3_APPROVER_ROLES",
    "STAGE_3_WRITE_APPROVAL_EXPIRY",
    "TwoPersonApproval",
    "assert_can_approve_read_only_report",
    "make_stage3_approval",
]
