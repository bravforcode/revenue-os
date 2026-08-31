"""
services/sea/payment_quota.py — Phase 5 mock-friendly payment quota tracker.

Spec: SEA proof-to-profit allows at most ONE paid channel per quarter per
tenant. This is the budget gate that prevents an over-eager tenant from
buying 4 diagnostics in Q3 against 4 different channels (which would
dilute the proof signal).

The check is per-calendar-quarter (Q1=Jan-Mar, Q2=Apr-Jun, ...), and
per-tenant. The mock mode is fully in-memory (per-process dict);
production mode persists to revenue_os_payment_events (added in a
follow-up migration).

Phase 5+ follow-ups:
  - Replace the in-memory store with a DB-backed lookup keyed on
    (tenant_id, calendar_quarter).
  - Add refund handling: a refund decrements the count, but only if
    the same tenant re-pays in the same quarter.
  - Add audit event: PAYMENT_QUOTA_EXCEEDED (extends ALL_EVENTS in
    core/sea/audit_chain.py).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


@dataclass(frozen=True)
class CalendarQuarter:
    """A calendar quarter, e.g. 2026-Q3."""
    year: int
    quarter: int  # 1..4

    def __post_init__(self) -> None:
        if self.quarter not in {1, 2, 3, 4}:
            raise ValueError(f"quarter must be 1..4, got {self.quarter!r}")
        if self.year < 2000 or self.year > 2100:
            raise ValueError(f"year out of plausible range, got {self.year!r}")

    @classmethod
    def from_date(cls, dt: datetime) -> "CalendarQuarter":
        return cls(year=dt.year, quarter=(dt.month - 1) // 3 + 1)

    def __str__(self) -> str:
        return f"{self.year}-Q{self.quarter}"


@dataclass(frozen=True)
class PaymentEvent:
    """A single successful payment, used to count against the quota."""
    tenant_id: str
    channel: str
    amount_minor: int
    currency: str
    paid_at: datetime
    stripe_session_id: str


class QuotaExceeded(Exception):
    """Raised when a tenant tries to pay for a 2nd channel in the same quarter."""


class PaymentQuotaTracker:
    """Per-tenant, per-quarter channel counter.

    In-memory implementation (Phase 5 mock). The lock is per-instance,
    so callers should use one tracker per process (the FastAPI app
    state is the natural home). A future DB-backed implementation
    will replace the dict + lock with a unique index on
    (tenant_id, calendar_quarter, channel) and a count query.
    """

    MAX_CHANNELS_PER_QUARTER = 1

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # Map: (tenant_id, calendar_quarter) -> set of channels
        self._by_quarter: dict[tuple[str, CalendarQuarter], set[str]] = {}
        # Audit log: ordered list of accepted events (in-process only).
        self._events: list[PaymentEvent] = []

    def channels_used(
        self,
        tenant_id: str,
        quarter: Optional[CalendarQuarter] = None,
        now: Optional[datetime] = None,
    ) -> set[str]:
        """Return the set of channels already paid in this quarter."""
        if quarter is None:
            quarter = CalendarQuarter.from_date(now or datetime.now(tz=timezone.utc))
        with self._lock:
            return set(self._by_quarter.get((tenant_id, quarter), set()))

    def record_payment(
        self,
        event: PaymentEvent,
    ) -> None:
        """Record a successful payment. Raises QuotaExceeded if this
        payment would put the tenant over MAX_CHANNELS_PER_QUARTER."""
        quarter = CalendarQuarter.from_date(event.paid_at)
        with self._lock:
            used = self._by_quarter.setdefault((event.tenant_id, quarter), set())
            if event.channel in used:
                # Same channel in same quarter: idempotent accept.
                # (Stripe sends duplicate webhooks; we must dedupe.)
                return
            if len(used) >= self.MAX_CHANNELS_PER_QUARTER:
                raise QuotaExceeded(
                    f"tenant {event.tenant_id!r} has already paid for "
                    f"{sorted(used)} in {quarter}; refusing {event.channel!r}. "
                    f"Spec allows at most {self.MAX_CHANNELS_PER_QUARTER} "
                    f"channel per quarter."
                )
            used.add(event.channel)
            self._events.append(event)

    def reset(self, tenant_id: Optional[str] = None) -> None:
        """Test helper: clear all state (optionally scoped to a tenant)."""
        with self._lock:
            if tenant_id is None:
                self._by_quarter.clear()
                self._events.clear()
            else:
                keys = [k for k in self._by_quarter if k[0] == tenant_id]
                for k in keys:
                    del self._by_quarter[k]
                self._events = [
                    e for e in self._events if e.tenant_id != tenant_id
                ]


__all__ = [
    "CalendarQuarter",
    "PaymentEvent",
    "QuotaExceeded",
    "PaymentQuotaTracker",
]
