"""Pure dispatch-time policy; callers load every fact from tenant-owned records."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@dataclass(frozen=True)
class SendContext:
    tenant_id: str
    channel: str
    entitled: bool = False
    enabled: bool = False
    connected: bool = False
    approved: bool = False
    consent: bool = False
    timezone: str | None = None
    suppressed: bool = False
    kill_switch: bool = False
    paused: bool = False
    last_inbound_at: datetime | None = None
    is_friend: bool = False
    approved_template: bool = False
    recipient_eligible: bool = False


@dataclass(frozen=True)
class SendDecision:
    allowed: bool
    reason: str
    retry_at: datetime | None = None


def _recent(value: datetime | None, now: datetime, window: timedelta) -> bool:
    return bool(
        value is not None and value.tzinfo is not None
        and timedelta(0) <= now.astimezone(UTC) - value.astimezone(UTC) < window
    )


def evaluate_send(context: SendContext, *, now: datetime) -> SendDecision:
    """Fail closed on absent permission facts, return a safe quiet-hour retry time.

    ``recipient_eligible`` for X includes verified user OAuth scopes and recipient
    settings. ``approved_template`` for WhatsApp means a provider-approved template,
    not merely an approved local draft. No channel permission is inferred from a
    discovered address or from a subscription payment.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone aware")
    checks = (
        (bool(context.tenant_id.strip()), "tenant_required"),
        (context.channel in {"email", "line", "messenger", "instagram", "whatsapp", "x"},
         "channel_unsupported"),
        (not context.kill_switch, "kill_switch"),
        (not context.suppressed, "suppressed"),
        (not context.paused, "sequence_paused"),
        (context.entitled, "subscription_inactive"),
        (context.enabled, "channel_disabled"),
        (context.connected, "connection_inactive"),
        (context.approved, "approval_required"),
        (context.consent, "consent_required"),
        (bool(context.timezone), "timezone_required"),
    )
    for passed, reason in checks:
        if not passed:
            return SendDecision(False, reason)
    try:
        zone = ZoneInfo(context.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return SendDecision(False, "timezone_invalid")
    recent_day = _recent(context.last_inbound_at, now, timedelta(hours=24))
    if context.channel in {"messenger", "instagram"} and not recent_day:
        return SendDecision(False, "conversation_window")
    if context.channel == "whatsapp" and not (recent_day or context.approved_template):
        return SendDecision(False, "template_required")
    if context.channel == "line" and not (
        context.is_friend or _recent(context.last_inbound_at, now, timedelta(days=7))
    ):
        return SendDecision(False, "conversation_window")
    if context.channel == "x" and not context.recipient_eligible:
        return SendDecision(False, "recipient_ineligible")
    local = now.astimezone(zone)
    if local.weekday() >= 5 or not 9 <= local.hour < 18:
        next_day = local.date()
        if local.hour >= 18:
            next_day += timedelta(days=1)
        while next_day.weekday() >= 5:
            next_day += timedelta(days=1)
        retry_at = datetime.combine(next_day, time(9), tzinfo=zone).astimezone(UTC)
        return SendDecision(False, "quiet_hours", retry_at)
    return SendDecision(True, "allowed")


_OPT_OUT = re.compile(
    r"^\s*(?:(?:please\s+)?(?:stop|unsubscribe|opt\s*out|berhenti)\b|หยุด|ยกเลิก)",
    re.IGNORECASE,
)


def is_opt_out(text: str) -> bool:
    """Recognize explicit leading opt-out commands without substring matching."""
    return bool(_OPT_OUT.search(text))
