"""
tests/test_sea_skip_if_done.py — Phase 6 skip-if-done semantics for SEA writes.

Pattern adapted from C:\auto-post\backend\tasks\\content_engine_tasks.py:
_publish_reel (lines 537-578) which never double-posts when a platform
id is already set.

Asserts:
  1. plan_for_action returns the right platform list per allowlist action.
  2. plan_for_action rejects non-allowlist actions.
  3. should_skip_leg returns False when no existing ids.
  4. should_skip_leg returns True when the platform id is set.
  5. update_per_platform_ids returns a NEW dict (immutable input).
  6. fold_leg_results: all-skipped -> no error, ids preserved.
  7. fold_leg_results: success -> ids merged, no error.
  8. fold_leg_results: failure -> error returned, partial id NOT added.
  9. fold_leg_results: mixed (skip + success + failure) -> error wins.
  10. assert_status_valid rejects garbage status strings.
"""
from __future__ import annotations

import pytest

from revenue_os.services.sea.skip_if_done import (
    STATUS_CHOICES,
    STATUS_EXECUTED,
    STATUS_UPLOADING,
    LegResult,
    WriteLegPlan,
    assert_status_valid,
    fold_leg_results,
    plan_for_action,
    should_skip_leg,
    update_per_platform_ids,
)

# ── plan_for_action ─────────────────────────────────────────────────────


def test_plan_for_action_shopify_product_price_draft():
    plan = plan_for_action("shopify.product_price_draft")
    assert isinstance(plan, WriteLegPlan)
    assert plan.action == "shopify.product_price_draft"
    assert plan.platforms == ("shopify",)


def test_plan_for_action_market_config():
    plan = plan_for_action("shopify.market_config_draft")
    assert plan.platforms == ("shopify",)


def test_plan_for_action_campaign_draft():
    plan = plan_for_action("shopify.campaign_draft")
    assert plan.platforms == ("shopify",)


def test_plan_for_action_rejects_non_allowlist():
    with pytest.raises(ValueError) as exc_info:
        plan_for_action("shopify.order_create")  # excluded per spec L278
    assert "STAGE_3_WRITE_ALLOWLIST" in str(exc_info.value)


def test_plan_for_action_rejects_garbage():
    with pytest.raises(ValueError):
        plan_for_action("not.a.real.action")


# ── should_skip_leg ─────────────────────────────────────────────────────


def test_should_skip_leg_false_when_no_existing_ids():
    assert should_skip_leg(platform="shopify", existing_ids=None) is False
    assert should_skip_leg(platform="shopify", existing_ids={}) is False


def test_should_skip_leg_false_when_other_platform_done():
    """Other platform done does NOT skip shopify."""
    assert should_skip_leg(
        platform="shopify", existing_ids={"tiktok": "tt_123"},
    ) is False


def test_should_skip_leg_true_when_platform_id_set():
    assert should_skip_leg(
        platform="shopify", existing_ids={"shopify": "gid://shopify/Product/123"},
    ) is True


def test_should_skip_leg_false_when_id_empty_string():
    """Empty string id is treated as 'not set' (defensive)."""
    assert should_skip_leg(
        platform="shopify", existing_ids={"shopify": ""},
    ) is False


# ── update_per_platform_ids ─────────────────────────────────────────────


def test_update_per_platform_ids_returns_new_dict():
    """update_per_platform_ids does NOT mutate the input."""
    original = {"tiktok": "tt_123"}
    out = update_per_platform_ids(
        platform="shopify", published_id="gid://shopify/Product/42",
        existing_ids=original,
    )
    assert out == {"tiktok": "tt_123", "shopify": "gid://shopify/Product/42"}
    assert original == {"tiktok": "tt_123"}  # immutable


def test_update_per_platform_ids_overwrites():
    """Same platform called twice -> second id wins."""
    out = update_per_platform_ids(
        platform="shopify", published_id="gid://shopify/Product/42",
        existing_ids={"shopify": "OLD_ID"},
    )
    assert out["shopify"] == "gid://shopify/Product/42"


def test_update_per_platform_ids_handles_none():
    """existing_ids=None is treated as empty dict."""
    out = update_per_platform_ids(
        platform="shopify", published_id="gid://shopify/Product/42",
        existing_ids=None,
    )
    assert out == {"shopify": "gid://shopify/Product/42"}


# ── fold_leg_results ────────────────────────────────────────────────────


def test_fold_leg_results_all_skipped_no_error():
    """Every leg is skipped -> no error, ids preserved as-is."""
    legs = [
        LegResult(platform="shopify", skipped=True, published_id="ignored"),
    ]
    final, err = fold_leg_results(
        per_platform_ids={"shopify": "OLD_ID"},
        leg_results=legs,
    )
    assert final == {"shopify": "OLD_ID"}
    assert err is None


def test_fold_leg_results_success_merges_id():
    """One successful leg -> id added, no error."""
    legs = [
        LegResult(platform="shopify", skipped=False,
                  published_id="gid://shopify/Product/42"),
    ]
    final, err = fold_leg_results(
        per_platform_ids=None,
        leg_results=legs,
    )
    assert final == {"shopify": "gid://shopify/Product/42"}
    assert err is None


def test_fold_leg_results_failure_returns_error_no_partial():
    """Failed leg -> error message, partial id NOT added."""
    legs = [
        LegResult(platform="shopify", skipped=False,
                  published_id="gid://shopify/Product/42",
                  error="timeout"),
    ]
    final, err = fold_leg_results(
        per_platform_ids=None,
        leg_results=legs,
    )
    # Even though published_id was set, the error wins and the id
    # is NOT committed (auto-post: 580-589 — "all legs done on earlier
    # attempts" vs "no credentials" are different paths).
    assert final == {}
    assert err is not None
    assert "shopify" in err
    assert "timeout" in err


def test_fold_leg_results_mixed_skip_success_no_error():
    """Skipped leg + successful leg -> both kept, no error."""
    legs = [
        LegResult(platform="shopify", skipped=True),
        LegResult(platform="tiktok", skipped=False, published_id="tt_1"),
    ]
    final, err = fold_leg_results(
        per_platform_ids={"shopify": "OLD"},
        leg_results=legs,
    )
    assert final == {"shopify": "OLD", "tiktok": "tt_1"}
    assert err is None


def test_fold_leg_results_mixed_with_failure_error_wins():
    """Skip + success + failure -> error from the failure wins."""
    legs = [
        LegResult(platform="shopify", skipped=True),
        LegResult(platform="tiktok", skipped=False, published_id="tt_1"),
        LegResult(platform="meta", skipped=False, error="rate_limit"),
    ]
    final, err = fold_leg_results(
        per_platform_ids=None,
        leg_results=legs,
    )
    assert err is not None
    assert "meta" in err
    assert "rate_limit" in err
    # Successful leg is also discarded on failure (atomic semantics).
    assert "tiktok" not in final


# ── assert_status_valid ─────────────────────────────────────────────────


@pytest.mark.parametrize("ok", [
    "pending", "uploading", "executed", "failed", "rejected",
])
def test_assert_status_valid_accepts_known(ok):
    assert_status_valid(ok)  # must not raise


@pytest.mark.parametrize("bad", [
    "PENDING", "", "uploadoing", "execute", "FAIL", "ok",
])
def test_assert_status_valid_rejects_unknown(bad):
    with pytest.raises(ValueError):
        assert_status_valid(bad)


def test_status_choices_constant_matches_known_values():
    """Sanity: the module exposes the 5 status values we care about."""
    assert STATUS_CHOICES == frozenset({
        "pending", "uploading", "executed", "failed", "rejected",
    })
    assert STATUS_UPLOADING in STATUS_CHOICES
    assert STATUS_EXECUTED in STATUS_CHOICES


# ── Multi-leg registry tests (Phase 7+) ───────────────────────────


def test_platform_registry_contains_cross_platform_pilot():
    from revenue_os.services.sea.skip_if_done import STAGE_3_PLATFORM_REGISTRY
    assert "campaign.cross_platform_pilot" in STAGE_3_PLATFORM_REGISTRY
    assert STAGE_3_PLATFORM_REGISTRY["campaign.cross_platform_pilot"] == ("shopify", "tiktok", "meta")


def test_plan_for_action_multi_leg_returns_three_platforms():
    from revenue_os.services.sea.skip_if_done import plan_for_action
    plan = plan_for_action("campaign.cross_platform_pilot")
    assert plan.action == "campaign.cross_platform_pilot"
    assert plan.platforms == ("shopify", "tiktok", "meta")


def test_plan_for_action_single_leg_still_works():
    """Legacy single-leg actions keep their hardcoded single-leg fallback."""
    from revenue_os.services.sea.skip_if_done import plan_for_action
    plan = plan_for_action("shopify.product_price_draft")
    assert plan.platforms == ("shopify",)


def test_plan_for_action_unknown_action_raises():
    from revenue_os.services.sea.skip_if_done import plan_for_action
    with pytest.raises(ValueError, match="not in STAGE_3_WRITE_ALLOWLIST"):
        plan_for_action("nonexistent.action")
