"""
tests/test_sea_outbox_fanout.py — Phase 5 transactional outbox fan-out.

Asserts:
  1. Subscriber registry is idempotent (same fn twice = 1 entry).
  2. unregister / reset work.
  3. publish_to_subscribers calls every subscriber with (type, payload).
  4. A subscriber exception is logged but does not fail the publisher.
  5. publish_sea_write_event inserts an OutboxEvent row in the same session.
  6. Invalid event_type (not in SEA_WRITE_EVENTS) -> ValueError.
  7. list_sea_write_events returns the right events for a tenant.
  8. The payload carries tenant_id, event_type, emitted_at.
"""
from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from revenue_os.services.sea.outbox_fanout import (
    SEA_WRITE_AGGREGATE_TYPE,
    SEA_WRITE_EVENTS,
    list_sea_write_events,
    list_subscribers,
    publish_sea_write_event,
    publish_to_subscribers,
    register_subscriber,
    reset_subscribers,
    unregister_subscriber,
)


# ── Subscriber registry tests (no DB) ──────────────────────────────────


def test_register_subscriber_idempotent():
    """Same fn twice -> 1 entry."""
    reset_subscribers()
    def my_fn(_t, _p): pass
    register_subscriber(my_fn)
    register_subscriber(my_fn)
    register_subscriber(my_fn)
    assert len(list_subscribers()) == 1
    reset_subscribers()


def test_unregister_subscriber():
    """unregister removes exactly the registered fn."""
    reset_subscribers()
    def a(_t, _p): pass
    def b(_t, _p): pass
    register_subscriber(a)
    register_subscriber(b)
    unregister_subscriber(a)
    assert list_subscribers() == [b]
    reset_subscribers()


def test_unregister_unknown_is_noop():
    """unregister(fn) where fn was never registered -> no error."""
    reset_subscribers()
    def ghost(_t, _p): pass
    unregister_subscriber(ghost)  # should NOT raise
    assert list_subscribers() == []
    reset_subscribers()


def test_reset_clears_all():
    """reset_subscribers() drops every registered fn."""
    reset_subscribers()
    def a(_t, _p): pass
    def b(_t, _p): pass
    register_subscriber(a)
    register_subscriber(b)
    assert len(list_subscribers()) == 2
    reset_subscribers()
    assert list_subscribers() == []


def test_publish_calls_every_subscriber():
    """publish_to_subscribers invokes each fn with (type, payload)."""
    reset_subscribers()
    received: list[tuple[str, dict]] = []
    register_subscriber(lambda t, p: received.append((t, p)))
    register_subscriber(lambda t, p: received.append((t, p)))
    publish_to_subscribers("test.event", {"k": "v"})
    assert len(received) == 2
    assert all(r == ("test.event", {"k": "v"}) for r in received)
    reset_subscribers()


def test_publish_swallows_subscriber_exception():
    """A failing subscriber is logged, other subscribers still run."""
    reset_subscribers()
    received: list[str] = []

    def good(_t, _p):
        received.append("good")

    def bad(_t, _p):
        raise RuntimeError("intentional")

    register_subscriber(bad)  # first — should fail
    register_subscriber(good)  # second — should still run
    publish_to_subscribers("test.event", {})  # must not raise
    assert received == ["good"]
    reset_subscribers()


# ── Outbox write tests (require DB) ────────────────────────────────────


@pytest.mark.anyio
async def test_publish_sea_write_event_persists(db_session: AsyncSession):
    """publish_sea_write_event inserts an OutboxEvent row."""
    row = await publish_sea_write_event(
        db_session,
        event_type="write.approved",
        aggregate_id="approval_xyz",
        tenant_id="t-1",
        payload={"approval_id": "approval_xyz", "action": "shopify.product_price_draft"},
    )
    assert row.id is not None
    assert row.aggregate_type == SEA_WRITE_AGGREGATE_TYPE
    assert row.aggregate_id == "approval_xyz"
    assert row.event_type == "write.approved"
    assert row.payload["tenant_id"] == "t-1"
    assert row.payload["event_type"] == "write.approved"
    assert "emitted_at" in row.payload


@pytest.mark.anyio
async def test_publish_sea_write_event_rejects_invalid_type(
    db_session: AsyncSession,
):
    """Unknown event_type -> ValueError (fail-closed)."""
    with pytest.raises(ValueError) as exc_info:
        await publish_sea_write_event(
            db_session,
            event_type="not.a.known.event",
            aggregate_id="x",
            tenant_id="t-1",
            payload={},
        )
    assert "not a SEA write event" in str(exc_info.value)


@pytest.mark.anyio
async def test_list_sea_write_events_filters_by_tenant(db_session: AsyncSession):
    """list_sea_write_events returns only the tenant's events."""
    await publish_sea_write_event(
        db_session,
        event_type="write.requested", aggregate_id="a1", tenant_id="t-1",
        payload={"approval_id": "a1"},
    )
    await publish_sea_write_event(
        db_session,
        event_type="write.executed", aggregate_id="a2", tenant_id="t-1",
        payload={"approval_id": "a2"},
    )
    await publish_sea_write_event(
        db_session,
        event_type="write.requested", aggregate_id="b1", tenant_id="t-2",
        payload={"approval_id": "b1"},
    )
    rows = await list_sea_write_events(db_session, tenant_id="t-1", limit=10)
    assert len(rows) == 2
    assert all(r.payload["tenant_id"] == "t-1" for r in rows)
    # Other tenant's row is filtered out.
    aggregate_ids = {r.aggregate_id for r in rows}
    assert aggregate_ids == {"a1", "a2"}


@pytest.mark.anyio
async def test_sea_write_events_constant_has_four_types():
    """Sanity: SEA_WRITE_EVENTS has exactly 4 members (matches audit chain)."""
    assert SEA_WRITE_EVENTS == frozenset({
        "write.requested", "write.approved", "write.rejected", "write.executed",
    })
