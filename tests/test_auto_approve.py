"""Tests for the auto-approval policy (ApprovalService.create_approval).

Policy is env-driven (AUTO_APPROVE_OBJECT_TYPES / AUTO_APPROVE_AGENTS),
default empty = disabled (items stay pending). Uses the live test DB.
"""
from __future__ import annotations

from uuid import uuid4

import pytest

from revenue_os.enums import ApprovalStatus
from revenue_os.services.approval_service import (
    ApprovalService,
    auto_approve_decision,
)


def _kwargs(**over):
    base = {
        "object_type": "content_post",
        "object_id": uuid4(),
        "title": "Test approval",
        "requested_by_agent": "visionary_agent",
    }
    base.update(over)
    return base


class TestAutoApproveDecisionPure:
    """auto_approve_decision is pure (env in, reason-or-None out)."""

    def test_disabled_by_default(self, monkeypatch):
        monkeypatch.delenv("AUTO_APPROVE_OBJECT_TYPES", raising=False)
        monkeypatch.delenv("AUTO_APPROVE_AGENTS", raising=False)
        assert auto_approve_decision(
            object_type="content_post", requested_by_agent="x"
        ) is None

    def test_object_type_match(self, monkeypatch):
        monkeypatch.setenv("AUTO_APPROVE_OBJECT_TYPES", "content_post, payout")
        monkeypatch.delenv("AUTO_APPROVE_AGENTS", raising=False)
        reason = auto_approve_decision(
            object_type="content_post", requested_by_agent="someone"
        )
        assert reason is not None and "content_post" in reason

    def test_agent_match(self, monkeypatch):
        monkeypatch.delenv("AUTO_APPROVE_OBJECT_TYPES", raising=False)
        monkeypatch.setenv("AUTO_APPROVE_AGENTS", "visionary_agent")
        reason = auto_approve_decision(
            object_type="something_else", requested_by_agent="Visionary_Agent"
        )
        assert reason is not None  # case-insensitive

    def test_wildcard(self, monkeypatch):
        monkeypatch.setenv("AUTO_APPROVE_OBJECT_TYPES", "*")
        assert auto_approve_decision(object_type="anything", requested_by_agent=None) is not None

    def test_no_match_stays_pending(self, monkeypatch):
        monkeypatch.setenv("AUTO_APPROVE_OBJECT_TYPES", "payout")
        monkeypatch.setenv("AUTO_APPROVE_AGENTS", "other_agent")
        assert auto_approve_decision(
            object_type="content_post", requested_by_agent="visionary_agent"
        ) is None


class TestCreateApprovalPolicyDB:
    @pytest.mark.asyncio
    async def test_default_off_stays_pending(self, db_session, monkeypatch):
        monkeypatch.delenv("AUTO_APPROVE_OBJECT_TYPES", raising=False)
        monkeypatch.delenv("AUTO_APPROVE_AGENTS", raising=False)
        ap = await ApprovalService.create_approval(db_session, **_kwargs())
        await db_session.commit()
        assert ap.status == ApprovalStatus.PENDING
        assert ap.reviewed_at is None

    @pytest.mark.asyncio
    async def test_allowlisted_type_auto_approves(self, db_session, monkeypatch):
        monkeypatch.setenv("AUTO_APPROVE_OBJECT_TYPES", "content_post")
        monkeypatch.delenv("AUTO_APPROVE_AGENTS", raising=False)
        ap = await ApprovalService.create_approval(db_session, **_kwargs())
        await db_session.commit()
        assert ap.status == ApprovalStatus.APPROVED
        assert ap.reviewed_at is not None
        assert ap.ceo_notes is not None and "auto-approved by policy" in ap.ceo_notes

    @pytest.mark.asyncio
    async def test_allowlisted_agent_auto_approves(self, db_session, monkeypatch):
        monkeypatch.delenv("AUTO_APPROVE_OBJECT_TYPES", raising=False)
        monkeypatch.setenv("AUTO_APPROVE_AGENTS", "visionary_agent")
        ap = await ApprovalService.create_approval(
            db_session, **_kwargs(object_type="unlisted_type")
        )
        await db_session.commit()
        assert ap.status == ApprovalStatus.APPROVED

    @pytest.mark.asyncio
    async def test_auto_approved_writes_audit_row(self, db_session, monkeypatch):
        from sqlalchemy import select

        from revenue_os.models import AuditLog

        monkeypatch.setenv("AUTO_APPROVE_OBJECT_TYPES", "*")
        ap = await ApprovalService.create_approval(db_session, **_kwargs())
        await db_session.commit()
        rows = (await db_session.execute(
            select(AuditLog).where(AuditLog.event_type == "approval.auto_approved")
        )).scalars().all()
        assert any(
            str(ap.id) in (r.metadata_ or {}).get("approval_id", "") for r in rows
        )

    @pytest.mark.asyncio
    async def test_non_matching_stays_pending(self, db_session, monkeypatch):
        monkeypatch.setenv("AUTO_APPROVE_OBJECT_TYPES", "payout")
        monkeypatch.setenv("AUTO_APPROVE_AGENTS", "other")
        ap = await ApprovalService.create_approval(db_session, **_kwargs())
        await db_session.commit()
        assert ap.status == ApprovalStatus.PENDING


class TestPolicyEndpoint:
    @pytest.mark.asyncio
    async def test_policy_endpoint_reflects_env(self, monkeypatch):
        from revenue_os.api.approvals import auto_approve_policy

        monkeypatch.setenv("AUTO_APPROVE_OBJECT_TYPES", "content_post")
        monkeypatch.delenv("AUTO_APPROVE_AGENTS", raising=False)
        out = await auto_approve_policy(current_user={"role": "viewer"})
        assert out["enabled"] is True
        assert out["object_types"] == ["content_post"]
        assert out["agents"] == []

    @pytest.mark.asyncio
    async def test_policy_endpoint_disabled(self, monkeypatch):
        from revenue_os.api.approvals import auto_approve_policy

        monkeypatch.delenv("AUTO_APPROVE_OBJECT_TYPES", raising=False)
        monkeypatch.delenv("AUTO_APPROVE_AGENTS", raising=False)
        out = await auto_approve_policy(current_user={"role": "viewer"})
        assert out["enabled"] is False
