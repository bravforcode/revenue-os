"""
test_sea_approval_2person.py — spec L284-288 two-person approval policy.

Stage 3: tenant_owner + graxia_operator, 24h expiry, no self-approve.
Read-only: tenant_owner or analyst, 7d expiry.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.sea.policy.approval import (
    STAGE_3_APPROVER_ROLES,
    STAGE_3_WRITE_APPROVAL_EXPIRY,
    READ_ONLY_APPROVAL_EXPIRY,
    ApprovalExpiredError,
    ApprovalPolicyError,
    MissingApproverError,
    SelfApprovalError,
    TwoPersonApproval,
    assert_can_approve_read_only_report,
)


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


def test_stage3_approval_window_is_24h():
    assert STAGE_3_WRITE_APPROVAL_EXPIRY == timedelta(hours=24)


def test_readonly_approval_window_is_7d():
    assert READ_ONLY_APPROVAL_EXPIRY == timedelta(days=7)


def test_two_approvers_different_people():
    a = TwoPersonApproval(
        approver_1="alice",
        approver_2="bob",
        approved_at=NOW,
        expires_at=NOW + timedelta(hours=24),
        requester="carol",
        role_pair=("tenant_owner", "graxia_operator"),
    )
    assert a.is_valid(NOW + timedelta(hours=23))


def test_two_approvers_required():
    with pytest.raises(MissingApproverError):
        TwoPersonApproval(
            approver_1="",
            approver_2="bob",
            approved_at=NOW,
            expires_at=NOW + timedelta(hours=24),
            requester="carol",
            role_pair=("tenant_owner", "graxia_operator"),
        )


def test_self_approve_by_approver_rejected():
    with pytest.raises(SelfApprovalError):
        TwoPersonApproval(
            approver_1="alice",
            approver_2="alice",
            approved_at=NOW,
            expires_at=NOW + timedelta(hours=24),
            requester="carol",
            role_pair=("tenant_owner", "graxia_operator"),
        )


def test_requester_cannot_be_approver():
    with pytest.raises(SelfApprovalError):
        TwoPersonApproval(
            approver_1="alice",
            approver_2="bob",
            approved_at=NOW,
            expires_at=NOW + timedelta(hours=24),
            requester="alice",  # ← requester == approver_1
            role_pair=("tenant_owner", "graxia_operator"),
        )


def test_approval_window_24h_expiry():
    a = TwoPersonApproval(
        approver_1="alice",
        approver_2="bob",
        approved_at=NOW,
        expires_at=NOW + timedelta(hours=24),
        requester="carol",
        role_pair=("tenant_owner", "graxia_operator"),
    )
    # before expiry
    assert a.is_valid(NOW + timedelta(hours=23, minutes=59))
    # at or after expiry
    assert not a.is_valid(NOW + timedelta(hours=24))
    assert not a.is_valid(NOW + timedelta(hours=25))


def test_role_pair_mismatch_raises():
    a = TwoPersonApproval(
        approver_1="alice",
        approver_2="bob",
        approved_at=NOW,
        expires_at=NOW + timedelta(hours=24),
        requester="carol",
        role_pair=("tenant_owner", "graxia_operator"),
    )
    with pytest.raises(ApprovalPolicyError):
        a.assert_valid_for(("tenant_owner", "compliance_reviewer"), NOW)


def test_readonly_self_approve_rejected():
    with pytest.raises(SelfApprovalError):
        assert_can_approve_read_only_report(
            approver="alice",
            requester="alice",
            now=NOW,
            approval_granted_at=NOW,
        )


def test_readonly_7d_expiry():
    granted = NOW
    past_now = NOW + timedelta(days=8)
    with pytest.raises(ApprovalExpiredError):
        assert_can_approve_read_only_report(
            approver="alice",
            requester="bob",
            now=past_now,
            approval_granted_at=granted,
        )
