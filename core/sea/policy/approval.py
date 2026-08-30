"""
Two-person approval policy. Spec L284-288.

- tenant_owner or designated analyst approval for read-only reports; expires 7d
- two-person approval for Stage 3: tenant_owner + graxia_operator; no self-approve
- write approval expires after 24 hours
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

# Spec L285, L287-288
READ_ONLY_APPROVAL_EXPIRY = timedelta(days=7)
STAGE_3_WRITE_APPROVAL_EXPIRY = timedelta(hours=24)

# Spec L286-288
STAGE_3_APPROVER_ROLES: tuple[str, ...] = ("tenant_owner", "graxia_operator")


class ApprovalPolicyError(Exception):
    pass


class SelfApprovalError(ApprovalPolicyError):
    pass


class ApprovalExpiredError(ApprovalPolicyError):
    pass


class MissingApproverError(ApprovalPolicyError):
    pass


@dataclass(frozen=True)
class TwoPersonApproval:
    """A two-person approval grant. The two approvers must be different
    people, and `requester` (the actor who triggered the approval flow) must
    be neither of them (no self-approve, spec L288)."""

    approver_1: str
    approver_2: str
    approved_at: datetime
    expires_at: datetime
    requester: str
    role_pair: tuple[str, ...]  # e.g. ("tenant_owner", "graxia_operator")

    def __post_init__(self) -> None:
        if not self.approver_1 or not self.approver_2:
            raise MissingApproverError("two approvers are required")
        if self.approver_1 == self.approver_2:
            raise SelfApprovalError("approver_1 and approver_2 must be different people")
        if self.requester == self.approver_1 or self.requester == self.approver_2:
            raise SelfApprovalError(
                f"requester {self.requester!r} cannot self-approve (spec L288)"
            )
        if self.expires_at <= self.approved_at:
            raise ValueError("expires_at must be after approved_at")

    def is_valid(self, now: datetime) -> bool:
        return self.approved_at <= now < self.expires_at

    def assert_valid_for(self, role_pair: tuple[str, ...], now: datetime) -> None:
        if self.role_pair != role_pair:
            raise ApprovalPolicyError(
                f"approval role pair {self.role_pair!r} != required {role_pair!r}"
            )
        if not self.is_valid(now):
            raise ApprovalExpiredError(
                f"approval expired at {self.expires_at.isoformat()}"
            )


def assert_can_approve_read_only_report(
    approver: str,
    requester: str,
    now: datetime,
    approval_granted_at: datetime,
) -> None:
    """Spec L285: read-only reports need tenant_owner or analyst approval;
    expires after 7 days."""
    if approver == requester:
        raise SelfApprovalError(f"approver {approver!r} cannot self-approve")
    if now - approval_granted_at > READ_ONLY_APPROVAL_EXPIRY:
        raise ApprovalExpiredError(
            f"read-only approval expired (granted {approval_granted_at.isoformat()}, "
            f"now {now.isoformat()}, max {READ_ONLY_APPROVAL_EXPIRY.days}d)"
        )
