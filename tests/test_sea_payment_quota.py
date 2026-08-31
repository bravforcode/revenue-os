"""
tests/test_sea_payment_quota.py — Phase 5 1-channel-per-quarter rule.

Asserts:
  1. CalendarQuarter parsing (Q1=Jan-Mar, etc.).
  2. First payment in a quarter is accepted.
  3. Same channel again is idempotent (Stripe sends duplicate webhooks).
  4. Second different channel in the same quarter -> QuotaExceeded.
  5. New quarter resets the quota.
  6. Different tenants have independent counters.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest

from revenue_os.services.sea.payment_quota import (
    CalendarQuarter,
    PaymentEvent,
    PaymentQuotaTracker,
    QuotaExceeded,
)


def _event(tenant_id: str, channel: str, paid_at: datetime,
           session_id: str = "sess_1") -> PaymentEvent:
    return PaymentEvent(
        tenant_id=tenant_id,
        channel=channel,
        amount_minor=490000,  # 4,900 THB
        currency="THB",
        paid_at=paid_at,
        stripe_session_id=session_id,
    )


def test_calendar_quarter_from_date():
    """Q1=Jan-Mar, Q2=Apr-Jun, Q3=Jul-Sep, Q4=Oct-Dec."""
    assert CalendarQuarter.from_date(datetime(2026, 1, 15, tzinfo=timezone.utc)).quarter == 1
    assert CalendarQuarter.from_date(datetime(2026, 3, 31, tzinfo=timezone.utc)).quarter == 1
    assert CalendarQuarter.from_date(datetime(2026, 4, 1, tzinfo=timezone.utc)).quarter == 2
    assert CalendarQuarter.from_date(datetime(2026, 6, 30, tzinfo=timezone.utc)).quarter == 2
    assert CalendarQuarter.from_date(datetime(2026, 7, 1, tzinfo=timezone.utc)).quarter == 3
    assert CalendarQuarter.from_date(datetime(2026, 9, 30, tzinfo=timezone.utc)).quarter == 3
    assert CalendarQuarter.from_date(datetime(2026, 10, 1, tzinfo=timezone.utc)).quarter == 4
    assert CalendarQuarter.from_date(datetime(2026, 12, 31, tzinfo=timezone.utc)).quarter == 4


def test_calendar_quarter_rejects_invalid():
    """quarter must be 1..4; year must be plausible."""
    with pytest.raises(ValueError):
        CalendarQuarter(year=2026, quarter=0)
    with pytest.raises(ValueError):
        CalendarQuarter(year=2026, quarter=5)
    with pytest.raises(ValueError):
        CalendarQuarter(year=1800, quarter=1)


def test_first_payment_in_quarter_accepted():
    """1st channel in Q3 2026 is accepted; channels_used returns it."""
    tracker = PaymentQuotaTracker()
    q3 = datetime(2026, 8, 15, tzinfo=timezone.utc)
    tracker.record_payment(_event("t-1", "shopify", q3))
    assert tracker.channels_used("t-1", CalendarQuarter(2026, 3)) == {"shopify"}


def test_same_channel_idempotent():
    """Stripe sends duplicate webhooks for the same session_id.
    record_payment() must dedupe by channel-in-quarter."""
    tracker = PaymentQuotaTracker()
    q3 = datetime(2026, 8, 15, tzinfo=timezone.utc)
    e = _event("t-1", "shopify", q3, session_id="sess_dup")
    tracker.record_payment(e)
    tracker.record_payment(e)  # duplicate
    tracker.record_payment(e)  # duplicate
    assert len(tracker.channels_used("t-1", CalendarQuarter(2026, 3))) == 1


def test_second_channel_same_quarter_rejected():
    """Spec: 1 channel per quarter per tenant. A 2nd channel -> QuotaExceeded."""
    tracker = PaymentQuotaTracker()
    q3 = datetime(2026, 8, 15, tzinfo=timezone.utc)
    tracker.record_payment(_event("t-1", "shopify", q3))
    with pytest.raises(QuotaExceeded) as exc_info:
        tracker.record_payment(_event("t-1", "lazada", q3))
    assert "shopify" in str(exc_info.value)
    assert "lazada" in str(exc_info.value)


def test_new_quarter_resets_quota():
    """Q3 saturates; Q4 starts fresh."""
    tracker = PaymentQuotaTracker()
    q3 = datetime(2026, 8, 15, tzinfo=timezone.utc)
    q4 = datetime(2026, 10, 1, tzinfo=timezone.utc)
    tracker.record_payment(_event("t-1", "shopify", q3))
    # Q4: lazada is allowed
    tracker.record_payment(_event("t-1", "lazada", q4))
    assert tracker.channels_used("t-1", CalendarQuarter(2026, 4)) == {"lazada"}
    # Q3 still saturated
    with pytest.raises(QuotaExceeded):
        tracker.record_payment(_event("t-1", "tiktok", q3))


def test_tenants_have_independent_counters():
    """t-A saturates in Q3; t-B is untouched."""
    tracker = PaymentQuotaTracker()
    q3 = datetime(2026, 8, 15, tzinfo=timezone.utc)
    tracker.record_payment(_event("t-A", "shopify", q3))
    # t-B can still pay in Q3
    tracker.record_payment(_event("t-B", "lazada", q3))
    assert tracker.channels_used("t-A", CalendarQuarter(2026, 3)) == {"shopify"}
    assert tracker.channels_used("t-B", CalendarQuarter(2026, 3)) == {"lazada"}


def test_reset_scoped_to_tenant():
    """reset(tenant_id='t-A') clears only t-A's data."""
    tracker = PaymentQuotaTracker()
    q3 = datetime(2026, 8, 15, tzinfo=timezone.utc)
    tracker.record_payment(_event("t-A", "shopify", q3))
    tracker.record_payment(_event("t-B", "lazada", q3))
    tracker.reset(tenant_id="t-A")
    assert tracker.channels_used("t-A", CalendarQuarter(2026, 3)) == set()
    assert tracker.channels_used("t-B", CalendarQuarter(2026, 3)) == {"lazada"}
