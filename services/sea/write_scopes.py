"""
services/sea/write_scopes.py — Stage 3 allowlist enforcement.

Spec L275-278: "Two-person approval for Stage 3: tenant_owner +
graxia_operator; expires after 24 hours; one-time-use nonce; action
must be in the allowlist; non-allowlisted action (e.g.
shopify.order_create, shopify.refund_create, shopify.payout_create,
shopify.campaign_publish, shopify.price_publish, shopify.message_send)
are explicitly excluded by scope_allowlist."

This module is the **service-layer** enforcement. Layer 1 (API guard)
is in the endpoint; layer 3 (DB role) is Phase 4+. Layer 2 lives here:
the service refuses to call a write method that isn't in the allowlist,
even if the API guard somehow let it through (defense in depth).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

try:
    from revenue_os.core.sea.policy.approval import (
        STAGE_3_APPROVER_ROLES,
        STAGE_3_WRITE_APPROVAL_EXPIRY,
        TwoPersonApproval,
    )
    from revenue_os.core.sea.stage_gate import (
        STAGE_3_WRITE_ALLOWLIST,
    )
    from revenue_os.services.sea.approval_policy import (
        make_stage3_approval as _m,
    )
except Exception:
    from core.sea.policy.approval import (
        STAGE_3_APPROVER_ROLES,
        STAGE_3_WRITE_APPROVAL_EXPIRY,
        TwoPersonApproval,
    )
    from core.sea.stage_gate import (
        STAGE_3_WRITE_ALLOWLIST,
    )
    from services.sea.approval_policy import (
        make_stage3_approval as _m,
    )


# Hard-excluded actions per spec L278. Even with a Stage 3 allowlist, these
# are NEVER permitted (defense in depth).
EXCLUDED_ACTIONS: frozenset[str] = frozenset({
    "shopify.order_create",
    "shopify.refund_create",
    "shopify.payout_create",
    "shopify.campaign_publish",
    "shopify.price_publish",
    "shopify.message_send",
})


class WriteScopeError(Exception):
    """Base for all write-scope errors."""


class ActionNotInAllowlist(WriteScopeError):
    """The requested action is not in the gate's scope_allowlist."""


class ActionExplicitlyExcluded(WriteScopeError):
    """The requested action is in the hard-excluded set (spec L278)."""


class ApprovalExpiredOrMissing(WriteScopeError):
    """The two-person approval is missing, expired, or invalid."""


@dataclass(frozen=True)
class WriteScopeCheck:
    """Result of asserting write-scope permissions.

    `allowed=True` means the action may proceed. `allowed=False` includes
    a `reason` describing the failure (defense layer 2 logging)."""
    allowed: bool
    action: str
    reason: str = ""
    approver_1: Optional[str] = None
    approver_2: Optional[str] = None
    expires_at: Optional[datetime] = None


def assert_writable(
    action: str,
    approval: TwoPersonApproval,
    now: Optional[datetime] = None,
) -> WriteScopeCheck:
    """Layer 2 service guard. Raises on rejection; returns on success.

    Order of checks (cheapest first):
      1. Action is in the hard-excluded set -> reject immediately.
      2. Action is in the spec allowlist (STAGE_3_WRITE_ALLOWLIST).
      3. Two-person approval is valid (not expired, both roles present).
    """
    if action in EXCLUDED_ACTIONS:
        raise ActionExplicitlyExcluded(
            f"action {action!r} is in the spec L278 hard-excluded set"
        )
    if action not in STAGE_3_WRITE_ALLOWLIST:
        raise ActionNotInAllowlist(
            f"action {action!r} not in STAGE_3_WRITE_ALLOWLIST "
            f"{sorted(STAGE_3_WRITE_ALLOWLIST)}"
        )
    if now is None:
        now = datetime.now(tz=timezone.utc)
    try:
        approval.assert_valid_for(STAGE_3_APPROVER_ROLES, now)
    except Exception as exc:
        raise ApprovalExpiredOrMissing(
            f"approval invalid for action {action!r}: {exc}"
        )
    return WriteScopeCheck(
        allowed=True,
        action=action,
        approver_1=approval.approver_1,
        approver_2=approval.approver_2,
        expires_at=approval.expires_at,
    )


def make_stage3_approval(
    *,
    approver_tenant_owner: str,
    approver_graxia_operator: str,
    requester: str,
    approved_at: Optional[datetime] = None,
) -> TwoPersonApproval:
    """Convenience: build a Stage-3 two-person approval with 24h expiry.

    See services/sea/approval_policy.py:make_stage3_approval for the same
    function (kept here for import locality). The try/except below picks
    the canonical revenue_os.* path first (same class identity as the
    test imports), falling back to the relative path for non-pytest
    execution contexts."""
    return _m(
        approver_tenant_owner=approver_tenant_owner,
        approver_graxia_operator=approver_graxia_operator,
        requester=requester,
        approved_at=approved_at,
    )


__all__ = [
    "EXCLUDED_ACTIONS",
    "WriteScopeError",
    "ActionNotInAllowlist",
    "ActionExplicitlyExcluded",
    "ApprovalExpiredOrMissing",
    "WriteScopeCheck",
    "assert_writable",
    "make_stage3_approval",
]
