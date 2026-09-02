"""
services/sea/skip_if_done.py — Phase 6 skip-if-done semantics for SEA writes.

Pattern adapted from C:\auto-post\backend\\models\\social.py:ReelQueueItem
and backend\tasks\\content_engine_tasks.py:_publish_reel (lines 537-578).
The auto-post project stores per-platform IDs (ig_media_id, fb_reel_id,
tiktok_publish_id, youtube_video_id) as top-level columns. For SEA we
keep the AuditLog + WriteRequest schema unchanged and store per-platform
ids in WriteRequest.result.per_platform_ids (JSONB).

Semantics:
  - A retry of a previously-executed write must NOT re-publish to a
    platform that already has an id. The id is the receipt.
  - The first leg sets the row status to "uploading". Once all legs
    either succeed (id present) or are skipped (id already present),
    the row flips to "executed". Any leg that fails flips the row to
    "failed" with a rejected_reason.

This module is the SINGLE source of truth for:
  - Which platforms are required (STAGE_3_WRITE_ALLOWLIST ⊆ action)
  - Which ids are stored (per-platform dict)
  - When to skip a leg (id present in result.per_platform_ids)
  - When to fail the whole row (any leg fails without skip)

A real implementation will:
  - Resolve action -> platforms via a registry (Phase 6+)
  - Fire each platform in parallel (asyncio.gather with concurrency limit)
  - Update the row in a single transaction

Phase 5 mock: all functions take an in-memory state (caller supplies
the current per_platform_ids dict) so tests can assert the skip /
update / fail logic without a real Shopify call.
"""
from __future__ import annotations

from dataclasses import dataclass

try:
    from revenue_os.core.sea.stage_gate import STAGE_3_WRITE_ALLOWLIST
except Exception:
    from core.sea.stage_gate import STAGE_3_WRITE_ALLOWLIST


# Status values the WriteRequest.state machine can hold.
STATUS_PENDING = "pending"
STATUS_UPLOADING = "uploading"
STATUS_EXECUTED = "executed"
STATUS_FAILED = "failed"
STATUS_REJECTED = "rejected"
STATUS_CHOICES: frozenset[str] = frozenset({
    STATUS_PENDING, STATUS_UPLOADING, STATUS_EXECUTED,
    STATUS_FAILED, STATUS_REJECTED,
})


# Status values the WriteApproval.state machine can hold.
APPROVAL_STATUS_ACTIVE = "active"
APPROVAL_STATUS_CONSUMED = "consumed"
APPROVAL_STATUS_EXPIRED = "expired"
APPROVAL_STATUS_REVOKED = "revoked"
APPROVAL_STATUS_CHOICES: frozenset[str] = frozenset({
    APPROVAL_STATUS_ACTIVE, APPROVAL_STATUS_CONSUMED,
    APPROVAL_STATUS_EXPIRED, APPROVAL_STATUS_REVOKED,
})


class SkipIfDoneError(Exception):
    """Raised when a leg fires but the platform id is already set
    (i.e. an external caller invoked us twice with the same state).
    Distinct from the legitimate skip path, which returns silently."""


@dataclass
class LegResult:
    """The outcome of a single platform leg."""
    platform: str
    skipped: bool = False
    published_id: str | None = None
    error: str | None = None


@dataclass
class WriteLegPlan:
    """The set of legs to fire for a given action. Built from
    STAGE_3_WRITE_ALLOWLIST (Phase 5 mock: every allowlist action
    fans out to a single 'shopify' leg; Phase 6+ will register
    per-action platform lists)."""
    action: str
    platforms: tuple[str, ...]


# Phase 5 mock registry: every allowlist action fires ONE shopify leg.
# Phase 6+ will replace this with a real action -> platforms map
# loaded from STAGE_3_PLATFORM_REGISTRY.
_PLATFORMS_PER_ACTION: dict[str, tuple[str, ...]] = {
    "shopify.product_price_draft": ("shopify",),
    "shopify.market_config_draft": ("shopify",),
    "shopify.campaign_draft": ("shopify",),
}


# Phase 7+: actions that fan out to multiple platforms. Each value is
# a tuple of platform names; the body in worker/tasks/sea_write_publisher.py
# dispatches per-platform via _real_publish_for_platform().
#
# The 3 legacy single-leg actions in _PLATFORMS_PER_ACTION stay there
# so existing tests + Phase 6 paths are not affected.
STAGE_3_PLATFORM_REGISTRY: dict[str, tuple[str, ...]] = {
    # Cross-platform campaign pilot: same campaign_id created on
    # Shopify (draft), TikTok Shop (draft product listing), and
    # Meta Ads (draft campaign). 2-person approval required; all 3
    # legs must succeed atomically (HR-04) or the row is marked
    # `failed` and no partial state is committed.
    "campaign.cross_platform_pilot": ("shopify", "tiktok", "meta"),
}


def plan_for_action(action: str) -> WriteLegPlan:
    """Resolve an action to the set of platforms to fire.

    Lookup order:
      1. STAGE_3_PLATFORM_REGISTRY (multi-leg actions, Phase 7+)
      2. _PLATFORMS_PER_ACTION (legacy single-leg, Phase 5/6)

    Raises ValueError if the action is not in STAGE_3_WRITE_ALLOWLIST.
    """
    if action not in STAGE_3_WRITE_ALLOWLIST:
        raise ValueError(
            f"action {action!r} is not in STAGE_3_WRITE_ALLOWLIST "
            f"{sorted(STAGE_3_WRITE_ALLOWLIST)}"
        )
    # Multi-leg registry takes precedence.
    if action in STAGE_3_PLATFORM_REGISTRY:
        platforms = STAGE_3_PLATFORM_REGISTRY[action]
        return WriteLegPlan(action=action, platforms=platforms)
    # Legacy single-leg fallback.
    platforms = _PLATFORMS_PER_ACTION.get(action, ())
    return WriteLegPlan(action=action, platforms=platforms)


def should_skip_leg(
    *,
    platform: str,
    existing_ids: dict[str, str] | None,
) -> bool:
    """Return True if this leg should be skipped (id already present).

    A retry of an already-executed leg MUST skip; otherwise we'd
    double-publish to the platform.
    """
    if not existing_ids:
        return False
    return platform in existing_ids and bool(existing_ids[platform])


def update_per_platform_ids(
    *,
    platform: str,
    published_id: str,
    existing_ids: dict[str, str] | None = None,
) -> dict[str, str]:
    """Return a NEW dict with the platform id set/overwritten.

    Pure function: never mutates the input.
    """
    out = dict(existing_ids or {})
    out[platform] = published_id
    return out


def fold_leg_results(
    *,
    per_platform_ids: dict[str, str] | None,
    leg_results: list[LegResult],
) -> tuple[dict[str, str], str | None]:
    """Fold a list of LegResults into (final_per_platform_ids, error).

    Atomic semantics: if ANY leg fails (error set, not skipped), the
    whole row fails and the partial successes are discarded. The
    per_platform_ids returned is the EXISTING dict, unchanged.

    - Skip legs (skipped=True) do not change the dict.
    - Successful legs (published_id set, error None) add to the dict.
    - Failed legs (error set) cause the whole row to fail; the
      failing leg's published_id (if any partial) is NOT added, AND
      the successful legs from earlier iterations are also rolled
      back to mirror the auto-post "all or nothing" policy.

    Returns:
        (final_per_platform_ids, error_message)
        error_message is None when all legs are skipped or successful.
    """
    existing = dict(per_platform_ids or {})
    # Pass 1: any failure? -> atomic failure returns the original
    # existing dict (no partial success).
    for leg in leg_results:
        if not leg.skipped and leg.error:
            return existing, f"{leg.platform}: {leg.error}"
    # Pass 2: all good (or all skipped) -> merge successful ids.
    final = dict(existing)
    for leg in leg_results:
        if leg.skipped:
            continue
        if leg.published_id:
            final[leg.platform] = leg.published_id
    return final, None


def assert_status_valid(status: str) -> None:
    """Fail-closed guard for any caller that builds a status string."""
    if status not in STATUS_CHOICES:
        raise ValueError(
            f"WriteRequest status {status!r} is not in {sorted(STATUS_CHOICES)}"
        )


__all__ = [
    "STATUS_PENDING",
    "STATUS_UPLOADING",
    "STATUS_EXECUTED",
    "STATUS_FAILED",
    "STATUS_REJECTED",
    "STATUS_CHOICES",
    "APPROVAL_STATUS_ACTIVE",
    "APPROVAL_STATUS_CONSUMED",
    "APPROVAL_STATUS_EXPIRED",
    "APPROVAL_STATUS_REVOKED",
    "APPROVAL_STATUS_CHOICES",
    "LegResult",
    "WriteLegPlan",
    "plan_for_action",
    "should_skip_leg",
    "update_per_platform_ids",
    "fold_leg_results",
    "assert_status_valid",
    "SkipIfDoneError",
    "STAGE_3_PLATFORM_REGISTRY",
]
