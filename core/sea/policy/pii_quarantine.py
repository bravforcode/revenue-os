"""
PII quarantine policy. Spec L229-239 (P0-NEW-2).

A PII quarantine record MAY be created only when all of:
  (a) the workflow is in PiiWorkflowRegistry with documented legal basis
  (b) approval: graxia_operator + compliance_reviewer (two-person, no self-approve)
  (c) field-encrypted with per-record data key wrapped by deployment secret manager
  (d) default retention 14 days, hard cap 30 days
  (e) every read/export emits pii.accessed / pii.exported audit event
Approval expiry 30 days; no renewal without a fresh two-person approval.

This module is the pure-Python policy + validation. The actual encryption
lives in services/sea/pii_quarantine_service.py.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

# Spec L235, L238
DEFAULT_RETENTION = timedelta(days=14)
HARD_CAP_RETENTION = timedelta(days=30)
APPROVAL_EXPIRY = timedelta(days=30)

# Spec L232-233: required approver roles (no self-approve)
APPROVER_ROLES: tuple[str, ...] = ("graxia_operator", "compliance_reviewer")


class PiiPolicyError(Exception):
    pass


class WorkflowNotRegistered(PiiPolicyError):
    pass


class ApprovalExpired(PiiPolicyError):
    pass


class SelfApproval(PiiPolicyError):
    pass


class MissingApproverRole(PiiPolicyError):
    pass


class RetentionExceedsCap(PiiPolicyError):
    pass


@dataclass(frozen=True)
class PiiApproval:
    """A two-person approval for a PII quarantine workflow."""
    graxia_operator: str
    compliance_reviewer: str
    approved_at: datetime
    expires_at: datetime

    def __post_init__(self) -> None:
        if not self.graxia_operator or not self.compliance_reviewer:
            raise MissingApproverRole("both graxia_operator and compliance_reviewer are required")
        if self.graxia_operator == self.compliance_reviewer:
            raise SelfApproval("graxia_operator and compliance_reviewer must be different people")
        if self.expires_at <= self.approved_at:
            raise ValueError("expires_at must be after approved_at")
        if (self.expires_at - self.approved_at) > APPROVAL_EXPIRY:
            raise ValueError(
                f"approval window must be <= {APPROVAL_EXPIRY.days} days (spec L238)"
            )

    def is_valid(self, now: datetime) -> bool:
        return self.approved_at <= now < self.expires_at


def assert_retention(retention: timedelta) -> None:
    """Spec L235: default 14d, hard cap 30d. Callers choose within bounds."""
    if retention <= timedelta(0):
        raise ValueError("retention must be positive")
    if retention > HARD_CAP_RETENTION:
        raise RetentionExceedsCap(
            f"retention {retention.days}d exceeds hard cap {HARD_CAP_RETENTION.days}d (spec L235)"
        )


def assert_can_create(
    *,
    workflow_registered: bool,
    approval: PiiApproval,
    requester: str,
    now: datetime,
    retention: timedelta,
) -> None:
    """Single entry point for the create-time policy. All-or-nothing: any
    failure raises."""
    if not workflow_registered:
        raise WorkflowNotRegistered(
            "no PiiWorkflowRegistry entry — PII quarantine requires a registered workflow"
        )
    if requester == approval.graxia_operator or requester == approval.compliance_reviewer:
        # The requester cannot also be one of the approvers (no self-approve).
        # Approval is granted by two *other* people; the requester is a third
        # party acting on behalf of the data subject.
        raise SelfApproval(
            f"requester {requester!r} cannot also be an approver "
            f"(spec L233: two-person, no self-approve)"
        )
    if not approval.is_valid(now):
        raise ApprovalExpired(
            f"approval expired at {approval.expires_at.isoformat()} (spec L238)"
        )
    assert_retention(retention)
