"""
Attribution key builder + late-event policy. Spec L341-350.

Key: tenant_id + experiment_id + external_order_id + event_type
event_type ∈ {order.created, order.paid, order.refunded, order.fulfilled,
              order.partial_return, order.full_return}

Late events: event_observed_at inside the active experiment window but
event_received_at > 7 days later → tagged `late_attribution` and excluded
from primary metrics.

Duplicate keys → reject with attribution_duplicate; emit attribution.rejected.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from schemas_pkg.sea_proof_to_profit import AttributionEventType

# Spec L347: 7-day late-event window
LATE_EVENT_THRESHOLD = timedelta(days=7)


@dataclass(frozen=True)
class AttributionKey:
    tenant_id: str
    experiment_id: str
    external_order_id: str
    event_type: AttributionEventType

    def as_str(self) -> str:
        return f"{self.tenant_id}|{self.experiment_id}|{self.external_order_id}|{self.event_type.value}"


def build_key(
    tenant_id: str,
    experiment_id: str,
    external_order_id: str,
    event_type: AttributionEventType | str,
) -> AttributionKey:
    if isinstance(event_type, str):
        event_type = AttributionEventType(event_type)
    if not tenant_id or not experiment_id or not external_order_id:
        raise ValueError("tenant_id, experiment_id, external_order_id are required")
    return AttributionKey(
        tenant_id=tenant_id,
        experiment_id=experiment_id,
        external_order_id=external_order_id,
        event_type=event_type,
    )


@dataclass(frozen=True)
class AttributionVerdict:
    key: str
    is_duplicate: bool
    is_late: bool
    in_active_window: bool
    include_in_primary: bool


class AttributionDuplicate(Exception):
    """Spec L349-350: same key already seen."""


def check_incoming(
    key: AttributionKey,
    event_observed_at: datetime,
    event_received_at: datetime,
    active_window_end: datetime | None,
    already_seen_keys: set[str],
) -> AttributionVerdict:
    """Single check covering duplicate + late + window policies.

    Caller passes `already_seen_keys` (DB lookup). active_window_end is the
    experiment's window end (UTC); pass None to mean "no window" (always inside).
    """
    if key.as_str() in already_seen_keys:
        raise AttributionDuplicate(key.as_str())

    if active_window_end is not None and event_observed_at > active_window_end:
        in_active_window = False
    else:
        in_active_window = True

    is_late = (event_received_at - event_observed_at) > LATE_EVENT_THRESHOLD
    include_in_primary = in_active_window and not is_late

    return AttributionVerdict(
        key=key.as_str(),
        is_duplicate=False,
        is_late=is_late,
        in_active_window=in_active_window,
        include_in_primary=include_in_primary,
    )
