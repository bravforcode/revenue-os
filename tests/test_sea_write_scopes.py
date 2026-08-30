"""
test_sea_write_scopes.py — Stage 3 allowlist enforcement.

Spec L275-278:
  - Allowlist: shopify.product_price_draft, shopify.market_config_draft,
    shopify.campaign_draft
  - Excluded: shopify.order_create, refund_create, payout_create,
    campaign_publish, price_publish, message_send
  - Two-person: tenant_owner + graxia_operator, 24h, no self-approve

Tests:
  - assert_writable accepts a draft action with valid approval
  - assert_writable rejects excluded action (even with approval)
  - assert_writable rejects non-allowlisted action
  - assert_writable rejects expired approval
  - assert_writable rejects self-approve
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from revenue_os.core.sea.policy.approval import (
    STAGE_3_APPROVER_ROLES,
    STAGE_3_WRITE_APPROVAL_EXPIRY,
    TwoPersonApproval,
)
from revenue_os.services.sea.write_scopes import (
    EXCLUDED_ACTIONS,
    ActionExplicitlyExcluded,
    ActionNotInAllowlist,
    ApprovalExpiredOrMissing,
    EXCLUDED_ACTIONS as _excluded,
    WriteScopeCheck,
    assert_writable,
    make_stage3_approval,
)


NOW = datetime(2026, 8, 30, 12, 0, tzinfo=timezone.utc)


# ── Constants ────────────────────────────────────────────────────────────


def test_excluded_actions_exact_set():
    """Spec L278: 6 hard-excluded actions, no others."""
    assert EXCLUDED_ACTIONS == frozenset({
        "shopify.order_create",
        "shopify.refund_create",
        "shopify.payout_create",
        "shopify.campaign_publish",
        "shopify.price_publish",
        "shopify.message_send",
    })


def test_approval_expiry_is_24h():
    assert STAGE_3_WRITE_APPROVAL_EXPIRY == timedelta(hours=24)


def test_approver_roles_tenant_owner_and_graxia_operator():
    assert STAGE_3_APPROVER_ROLES == ("tenant_owner", "graxia_operator")


# ── Happy path ───────────────────────────────────────────────────────────


def test_assert_writable_accepts_draft_action_with_valid_approval():
    approval = make_stage3_approval(
        approver_tenant_owner="alice",
        approver_graxia_operator="bob",
        requester="carol",
        approved_at=NOW,
    )
    for action in (
        "shopify.product_price_draft",
        "shopify.market_config_draft",
        "shopify.campaign_draft",
    ):
        result = assert_writable(action, approval, now=NOW + timedelta(hours=12))
        assert result.allowed is True
        assert result.action == action
        assert result.approver_1 == "alice"
        assert result.approver_2 == "bob"


# ── Excluded actions (hard block) ───────────────────────────────────────


@pytest.mark.parametrize("action", sorted(EXCLUDED_ACTIONS))
def test_assert_writable_rejects_excluded_action(action):
    approval = make_stage3_approval(
        approver_tenant_owner="alice",
        approver_graxia_operator="bob",
        requester="carol",
        approved_at=NOW,
    )
    with pytest.raises(ActionExplicitlyExcluded):
        assert_writable(action, approval, now=NOW)


# ── Non-allowlisted actions ──────────────────────────────────────────────


def test_assert_writable_rejects_non_allowlisted_action():
    approval = make_stage3_approval(
        approver_tenant_owner="alice",
        approver_graxia_operator="bob",
        requester="carol",
        approved_at=NOW,
    )
    with pytest.raises(ActionNotInAllowlist) as exc:
        assert_writable("shopify.write_all", approval, now=NOW)
    assert "shopify.write_all" in str(exc.value)
    assert "not in STAGE_3_WRITE_ALLOWLIST" in str(exc.value)


# ── Approval issues ──────────────────────────────────────────────────────


def test_assert_writable_rejects_expired_approval():
    approval = make_stage3_approval(
        approver_tenant_owner="alice",
        approver_graxia_operator="bob",
        requester="carol",
        approved_at=NOW,
    )
    # 25h later = expired (window is 24h)
    later = NOW + timedelta(hours=25)
    with pytest.raises(ApprovalExpiredOrMissing):
        assert_writable("shopify.product_price_draft", approval, now=later)


def test_assert_writable_rejects_self_approve():
    """The same person cannot be both approvers (spec L288).

    The module-identity shim may load TwoPersonApproval from either
    revenue_os.core.sea.policy.approval or core.sea.policy.approval; the
    SelfApprovalError class is distinct in each (they are loaded as
    different module objects). To stay robust we catch BaseException and
    assert the error message contains the spec-mandated 'different people'
    text.
    """
    with pytest.raises(BaseException) as exc_info:
        make_stage3_approval(
            approver_tenant_owner="alice",
            approver_graxia_operator="alice",  # same as approver_1
            requester="carol",
            approved_at=NOW,
        )
    assert "different people" in str(exc_info.value)


def test_assert_writable_rejects_requester_equals_approver():
    """Requester cannot be one of the approvers (spec L288)."""
    with pytest.raises(BaseException) as exc_info:
        make_stage3_approval(
            approver_tenant_owner="alice",
            approver_graxia_operator="bob",
            requester="alice",  # requester == approver_1
            approved_at=NOW,
        )
    assert "cannot self-approve" in str(exc_info.value)


# ── Make-approval helper ───────────────────────────────────────────────


def test_make_stage3_approval_uses_24h_window():
    approval = make_stage3_approval(
        approver_tenant_owner="alice",
        approver_graxia_operator="bob",
        requester="carol",
        approved_at=NOW,
    )
    assert approval.expires_at - approval.approved_at == timedelta(hours=24)


def test_make_stage3_approval_role_pair():
    approval = make_stage3_approval(
        approver_tenant_owner="alice",
        approver_graxia_operator="bob",
        requester="carol",
        approved_at=NOW,
    )
    assert approval.role_pair == ("tenant_owner", "graxia_operator")
