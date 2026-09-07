from dataclasses import replace
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from revenue_os.services.auto_post.governance.policy import (
    SendContext,
    evaluate_send,
    is_opt_out,
)

NOW = datetime(2026, 9, 7, 3, 0, tzinfo=UTC)  # Monday 10:00 Bangkok


def context(**changes):
    value = SendContext(
        tenant_id="merchant-a", channel="email", entitled=True, enabled=True,
        connected=True, approved=True, consent=True, timezone="Asia/Bangkok",
    )
    return replace(value, **changes)


def test_permissioned_email_allowed_during_working_hours():
    assert evaluate_send(context(), now=NOW).allowed


@pytest.mark.parametrize("changes,reason", [
    ({"tenant_id": ""}, "tenant_required"),
    ({"entitled": False}, "subscription_inactive"),
    ({"enabled": False}, "channel_disabled"),
    ({"connected": False}, "connection_inactive"),
    ({"approved": False}, "approval_required"),
    ({"consent": False}, "consent_required"),
    ({"suppressed": True}, "suppressed"),
    ({"kill_switch": True}, "kill_switch"),
    ({"paused": True}, "sequence_paused"),
    ({"timezone": None}, "timezone_required"),
    ({"timezone": "bogus"}, "timezone_invalid"),
    ({"channel": "unsupported"}, "channel_unsupported"),
])
def test_each_gate_fails_closed(changes, reason):
    decision = evaluate_send(context(**changes), now=NOW)
    assert not decision.allowed
    assert decision.reason == reason


@pytest.mark.parametrize("now", [
    NOW.replace(hour=1), NOW.replace(hour=11), NOW + timedelta(days=5),
])
def test_quiet_hours_and_weekends_defer(now):
    decision = evaluate_send(context(), now=now)
    assert decision.reason == "quiet_hours"
    assert decision.retry_at > now
    assert evaluate_send(context(), now=decision.retry_at).allowed


@pytest.mark.parametrize("channel", ["messenger", "instagram"])
def test_meta_requires_recent_inbound(channel):
    assert evaluate_send(context(channel=channel), now=NOW).reason == "conversation_window"
    assert evaluate_send(context(channel=channel, last_inbound_at=NOW-timedelta(hours=23)), now=NOW).allowed
    assert not evaluate_send(context(channel=channel, last_inbound_at=NOW-timedelta(hours=24)), now=NOW).allowed


def test_whatsapp_outside_window_requires_approved_template():
    assert evaluate_send(context(channel="whatsapp"), now=NOW).reason == "template_required"
    assert evaluate_send(context(channel="whatsapp", approved_template=True), now=NOW).allowed
    assert not evaluate_send(context(channel="whatsapp", consent=False, approved_template=True), now=NOW).allowed


def test_line_requires_friend_or_inbound_within_seven_days():
    assert evaluate_send(context(channel="line"), now=NOW).reason == "conversation_window"
    assert evaluate_send(context(channel="line", is_friend=True), now=NOW).allowed
    assert evaluate_send(context(channel="line", last_inbound_at=NOW-timedelta(days=6)), now=NOW).allowed
    assert not evaluate_send(context(channel="line", last_inbound_at=NOW-timedelta(days=7)), now=NOW).allowed


def test_x_requires_user_oauth_and_recipient_eligibility():
    assert evaluate_send(context(channel="x"), now=NOW).reason == "recipient_ineligible"
    assert evaluate_send(context(channel="x", recipient_eligible=True), now=NOW).allowed


def test_future_inbound_timestamp_does_not_open_window():
    assert not evaluate_send(context(channel="messenger", last_inbound_at=NOW+timedelta(hours=1)), now=NOW).allowed


@pytest.mark.parametrize("text", ["STOP", "Unsubscribe please", "หยุด", "ยกเลิก", "berhenti", "  stop! "])
def test_optout_supported_languages(text):
    assert is_opt_out(text)


@pytest.mark.parametrize("text", ["unstoppable growth", "bus stop location", "", "thanks"])
def test_optout_does_not_match_unrelated_substrings(text):
    assert not is_opt_out(text)


def test_naive_clock_rejected():
    with pytest.raises(ValueError, match="timezone"):
        evaluate_send(context(), now=NOW.replace(tzinfo=None))


def test_conversation_window_uses_elapsed_time_across_dst():
    zone = ZoneInfo("America/New_York")
    now = datetime(2026, 11, 1, 18, tzinfo=zone)
    inbound = datetime(2026, 10, 31, 18, 30, tzinfo=zone)
    decision = evaluate_send(context(channel="messenger", timezone="Pacific/Auckland",
                                     last_inbound_at=inbound), now=now)
    assert decision.reason == "conversation_window"
