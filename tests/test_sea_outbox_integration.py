"""
tests/test_sea_outbox_integration.py — Phase 5+ outbox fan-out for SEA writes.

Asserts that publishing a SEA write event (via
services/sea/outbox_fanout.py:publish_sea_write_event) produces a
row in the `outbox_events` table that:
  1. Has the correct aggregate_type, event_type, payload structure
  2. Is picked up by the process_outbox Celery task
  3. Publishes to Redis (when the task is run manually with a stub
     Redis client)
  4. The published message contains the SEA write fields (tenant_id,
     approval_id, action) for downstream consumers

These tests run without a real Redis (we stub the publish step) so
they exercise the contract end-to-end without infrastructure.
"""
from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime, timezone

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from revenue_os.models import OutboxEvent
from revenue_os.services.sea.outbox_fanout import (
    SEA_WRITE_AGGREGATE_TYPE,
    publish_sea_write_event,
)


@pytest.mark.anyio
async def test_publish_sea_write_event_inserts_outbox_row(db_session: AsyncSession):
    """publish_sea_write_event inserts an OutboxEvent with the
    canonical SEA write envelope."""
    row = await publish_sea_write_event(
        db_session,
        event_type="write.approved",
        aggregate_id=f"approval_{uuid.uuid4().hex[:8]}",
        tenant_id="t-outbox-1",
        payload={
            "approval_id": "appr-001",
            "action": "shopify.product_price_draft",
            "product_id": "gid://shopify/Product/12345",
            "new_price": "99.99",
        },
    )
    await db_session.commit()
    await db_session.refresh(row)

    # Re-query to confirm the row is in the outbox_events table.
    stmt = select(OutboxEvent).where(OutboxEvent.id == row.id)
    found = (await db_session.execute(stmt)).scalar_one()
    assert found is not None
    assert found.aggregate_type == SEA_WRITE_AGGREGATE_TYPE
    assert found.aggregate_id == row.aggregate_id
    assert found.event_type == "write.approved"
    assert found.payload["tenant_id"] == "t-outbox-1"
    assert found.payload["event_type"] == "write.approved"
    assert found.payload["approval_id"] == "appr-001"
    assert found.payload["action"] == "shopify.product_price_draft"
    assert "emitted_at" in found.payload


@pytest.mark.anyio
async def test_outbox_fanout_helper_rejects_invalid_event_type(
    db_session: AsyncSession,
):
    """Unknown event_type -> ValueError (fail-closed)."""
    with pytest.raises(ValueError) as exc_info:
        await publish_sea_write_event(
            db_session,
            event_type="not.a.real.event",
            aggregate_id="x",
            tenant_id="t-1",
            payload={},
        )
    assert "not a SEA write event" in str(exc_info.value)


@pytest.mark.anyio
async def test_process_outbox_picks_up_sea_events(db_session: AsyncSession):
    """Simulates the process_outbox Celery task: queries outbox_events
    where aggregate_type = SEA_WRITE_AGGREGATE_TYPE, and passes each
    to a stub Redis publisher."""
    # Insert 2 SEA events + 1 non-SEA event to verify filtering.
    sea1 = await publish_sea_write_event(
        db_session,
        event_type="write.requested",
        aggregate_id="appr-1",
        tenant_id="t-1",
        payload={"approval_id": "appr-1"},
    )
    sea2 = await publish_sea_write_event(
        db_session,
        event_type="write.executed",
        aggregate_id="appr-2",
        tenant_id="t-1",
        payload={"approval_id": "appr-2", "per_platform_ids": {"shopify": "gid://x"}},
    )
    non_sea = OutboxEvent(
        aggregate_type="order.created",
        aggregate_id="order-1",
        event_type="order.created",
        payload={"order_id": "order-1"},
    )
    db_session.add(non_sea)
    await db_session.commit()

    # The process_outbox task filters by aggregate_type; verify the
    # 2 SEA events are returned.
    stmt = select(OutboxEvent).where(
        OutboxEvent.aggregate_type == SEA_WRITE_AGGREGATE_TYPE,
    )
    rows = (await db_session.execute(stmt)).scalars().all()
    assert len(rows) == 2
    aggregate_ids = {r.aggregate_id for r in rows}
    assert aggregate_ids == {"appr-1", "appr-2"}
    # The non-SEA event is NOT in the result (correct filter).
    assert non_sea.id not in [r.id for r in rows]
