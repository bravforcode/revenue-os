"""
test_sea_pii_quarantine.py — spec L229-239 PII quarantine policy (P0-NEW-2, HR_15).

Default 14d, hard cap 30d. Two-person approval (no self-approve). Workflow
must be registered.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.sea.policy.pii_quarantine import (
    DEFAULT_RETENTION,
    HARD_CAP_RETENTION,
    APPROVAL_EXPIRY,
    ApprovalExpired,
    MissingApproverRole,
    PiiApproval,
    RetentionExceedsCap,
    SelfApproval,
    WorkflowNotRegistered,
    assert_can_create,
    assert_retention,
)


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


def _ok_approval() -> PiiApproval:
    return PiiApproval(
        graxia_operator="alice",
        compliance_reviewer="bob",
        approved_at=NOW,
        expires_at=NOW + timedelta(days=30),
    )


def test_default_retention_is_14_days():
    assert DEFAULT_RETENTION == timedelta(days=14)


def test_hard_cap_is_30_days():
    assert HARD_CAP_RETENTION == timedelta(days=30)


def test_approval_window_max_30_days():
    with pytest.raises(ValueError):
        PiiApproval(
            graxia_operator="alice",
            compliance_reviewer="bob",
            approved_at=NOW,
            expires_at=NOW + timedelta(days=31),
        )


def test_two_approvers_required():
    with pytest.raises(MissingApproverRole):
        PiiApproval(
            graxia_operator="",
            compliance_reviewer="bob",
            approved_at=NOW,
            expires_at=NOW + timedelta(days=30),
        )


def test_self_approval_rejected():
    with pytest.raises(SelfApproval):
        PiiApproval(
            graxia_operator="alice",
            compliance_reviewer="alice",
            approved_at=NOW,
            expires_at=NOW + timedelta(days=30),
        )


def test_retention_cap():
    with pytest.raises(RetentionExceedsCap):
        assert_retention(timedelta(days=31))
    # 14d accepted
    assert_retention(timedelta(days=14))
    # 30d accepted
    assert_retention(timedelta(days=30))


def test_create_requires_registered_workflow():
    with pytest.raises(WorkflowNotRegistered):
        assert_can_create(
            workflow_registered=False,
            approval=_ok_approval(),
            requester="carol",
            now=NOW,
            retention=DEFAULT_RETENTION,
        )


def test_create_rejects_self_requester():
    # Requester cannot be one of the approvers.
    with pytest.raises(SelfApproval):
        assert_can_create(
            workflow_registered=True,
            approval=_ok_approval(),  # graxia_operator=alice
            requester="alice",
            now=NOW,
            retention=DEFAULT_RETENTION,
        )


def test_create_rejects_expired_approval():
    expired = _ok_approval()
    with pytest.raises(ApprovalExpired):
        assert_can_create(
            workflow_registered=True,
            approval=expired,
            requester="carol",
            now=expired.expires_at + timedelta(seconds=1),
            retention=DEFAULT_RETENTION,
        )


def test_create_accepts_valid():
    assert_can_create(
        workflow_registered=True,
        approval=_ok_approval(),
        requester="carol",
        now=NOW,
        retention=DEFAULT_RETENTION,
    )
