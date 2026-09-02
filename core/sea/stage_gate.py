"""
StageGate domain object. Spec L186-189: "Stage promotion is enforced by a
persisted `StageGate` record containing stage, build identifier, approver
roles, approval time, expiry, and scope allowlist."

This module holds the pure-Python domain object; services/sea/stage_gate_service.py
does the DB CRUD and the 5-layer enforcement helpers.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

# Stage-3 explicit action allowlist (spec L275-278).
STAGE_3_WRITE_ALLOWLIST: frozenset[str] = frozenset({
    "shopify.product_price_draft",
    "shopify.market_config_draft",
    "shopify.campaign_draft",
    # Phase 7+: multi-leg action — fans out to shopify + tiktok + meta.
    # See services/sea/skip_if_done.py:STAGE_3_PLATFORM_REGISTRY.
    "campaign.cross_platform_pilot",
})


# Stage-2 read scope allowlist (spec L272-273).
STAGE_2_READ_ALLOWLIST: frozenset[str] = frozenset({
    "shopify.orders.read",
    "shopify.products.read",
    "shopify.inventory.read",
    "shopify.shipping.read",
})


@dataclass(frozen=True)
class StageGate:
    """Pure-Python domain object. Persistence lives in revenue_os_stage_gates."""
    stage: int
    build_id: str
    approver_roles: tuple[str, ...]
    approved_at: datetime
    expires_at: datetime
    scope_allowlist: tuple[str, ...]
    created_by: str
    is_active: bool = True
    revoked_at: datetime | None = None
    revoked_reason: str | None = None

    def __post_init__(self) -> None:
        if self.stage not in {0, 1, 2, 3, 4}:
            raise ValueError(f"stage must be 0..4 (StageNumber), got {self.stage!r}")
        if self.expires_at <= self.approved_at:
            raise ValueError("expires_at must be after approved_at")

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    def allows(self, scope: str) -> bool:
        """True iff the gate is active, not expired, and the scope is in the
        allowlist (or the allowlist is empty, which means "any scope in stage
        is allowed")."""
        if not self.is_active or self.revoked_at is not None:
            return False
        if not self.scope_allowlist:
            return True
        return scope in self.scope_allowlist


class StageGateMissing(Exception):
    """No active gate exists for the required stage."""


class StageGateExpired(Exception):
    """Gate exists but has expired (spec L186-189, layer 1)."""


class StageGateScopeDenied(Exception):
    """Gate exists and is active, but does not allow the requested scope."""
