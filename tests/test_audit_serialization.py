"""Shared legacy/outreach audit helper concurrency on disposable PostgreSQL."""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from revenue_os.core.sea.audit_chain import canonical_event_bytes, verify_chain
from revenue_os.models import AuditLog, Lead, PiiQuarantine
from revenue_os.services.audit_helpers import record_audit

from . import test_outreach_billing as billing_tests

migration_database = billing_tests.migration_database
billing_db = billing_tests.billing_db


async def assert_chain(db):
    rows = list((await db.scalars(select(AuditLog).order_by(AuditLog.created_at, AuditLog.id))).all())
    events = [{"prev_hash": row.prev_hash, "event_hash": row.event_hash,
        "event_bytes": canonical_event_bytes(event_type=row.event_type, message=row.message,
            metadata=row.metadata_, object_type=row.object_type,
            object_id=str(row.object_id) if row.object_id else None, created_at=row.created_at)} for row in rows]
    assert verify_chain(events) == (True, None)
    return rows


@pytest.mark.parametrize("seeded", [False, True])
async def test_legacy_and_outreach_writers_share_one_chain(billing_db, seeded):
    if seeded:
        await record_audit(billing_db, event_type="legacy.seed", message="seed")
        await billing_db.commit()
    sessions = async_sessionmaker(billing_db.bind, expire_on_commit=False)
    async with sessions() as legacy, sessions() as outreach, sessions() as observer:
        from revenue_os.services.sea.diagnostic_queue import DiagnosticQueue

        second_pid = await outreach.scalar(text("SELECT pg_backend_pid()"))
        result = await DiagnosticQueue().enqueue(legacy, tenant_id="one", source_system="test",
            external_order_key="legacy-order", rows=[{"order": "legacy-order"}])
        assert result.accepted
        task = asyncio.create_task(record_audit(outreach, event_type="outreach.created", message="outreach writer"))
        try:
            async def reaches_database():
                while not task.done():
                    if await observer.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid = :pid AND NOT granted)"
                    ), {"pid": second_pid}):
                        return
                    await asyncio.sleep(0.01)
            await asyncio.wait_for(reaches_database(), timeout=5)
        finally:
            await legacy.commit()
            await asyncio.wait_for(task, timeout=10)
            await outreach.commit()
        rows = await assert_chain(observer)
        assert len(rows) == 2 + seeded


async def test_repeated_timestamp_cannot_fork_append_order(billing_db, monkeypatch):
    from revenue_os.services import audit_helpers

    identifiers = iter([UUID(int=3), UUID(int=2), UUID(int=1)])
    monkeypatch.setattr(audit_helpers, "uuid4", lambda: next(identifiers))
    fixed = datetime(2026, 9, 7, tzinfo=UTC)
    for index in range(3):
        await record_audit(billing_db, event_type="legacy.same_time", message=str(index), now=fixed)
    await billing_db.commit()
    assert [row.message for row in await assert_chain(billing_db)] == ["0", "1", "2"]


async def test_domain_changes_flush_before_shared_audit_lock(billing_db):
    lead = Lead(tenant_id="one")
    billing_db.add(lead)
    await billing_db.commit()
    identifier = lead.id
    sessions = async_sessionmaker(billing_db.bind, expire_on_commit=False)
    async with sessions() as writer, sessions() as holder, sessions() as observer:
        changed = await writer.get(Lead, identifier)
        changed.name = "pending domain update"
        await holder.scalar(select(Lead).where(Lead.id == identifier).with_for_update())
        writer_pid = await writer.scalar(text("SELECT pg_backend_pid()"))
        task = asyncio.create_task(record_audit(writer, event_type="legacy.update", message="update"))
        try:
            async def waiting_for_row():
                while True:
                    if await observer.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid = :pid "
                        "AND locktype = 'transactionid' AND NOT granted)"), {"pid": writer_pid}):
                        return
                    await asyncio.sleep(0.01)
            await asyncio.wait_for(waiting_for_row(), timeout=5)
            assert await holder.scalar(text("SELECT pg_try_advisory_xact_lock(74209135)"))
        finally:
            await holder.rollback()
            await asyncio.wait_for(task, timeout=10)
            await writer.commit()
        assert (await observer.get(Lead, identifier)).name == "pending domain update"
        await assert_chain(observer)


async def seed_quarantine(db):
    db.add_all([PiiQuarantine(workflow_id="retention-test", ciphertext=b"encrypted",
        data_key_wrapped=b"wrapped", nonce=b"nonce", aad=b"aad", created_by="test",
        retention_until=datetime.now(UTC) - timedelta(days=1)) for _ in range(3)])
    await db.commit()


async def test_purge_prepares_entire_batch_before_audit(billing_db, monkeypatch):
    from revenue_os.services import audit_helpers
    from revenue_os.services.sea.pii_quarantine_service import purge_expired

    await seed_quarantine(billing_db)
    original = audit_helpers.record_audit

    async def inspect_batch(db, **kwargs):
        rows = [row for row in db.identity_map.values() if isinstance(row, PiiQuarantine)]
        assert len(rows) == 3
        assert all(row.purged_at is not None for row in rows), "all row changes must precede audit locking"
        return await original(db, **kwargs)

    monkeypatch.setattr(audit_helpers, "record_audit", inspect_batch)
    assert await purge_expired(billing_db) == 3
    await billing_db.commit()
    assert len(await assert_chain(billing_db)) == 3


async def test_concurrent_purge_skips_owned_rows_without_duplicate_audits(billing_db, monkeypatch):
    from revenue_os.services import audit_helpers
    from revenue_os.services.sea.pii_quarantine_service import purge_expired

    await seed_quarantine(billing_db)
    original = audit_helpers.record_audit
    first_audited, release_first = asyncio.Event(), asyncio.Event()
    sessions = async_sessionmaker(billing_db.bind, expire_on_commit=False)
    async with sessions() as first_db, sessions() as second_db, sessions() as observer:
        async def hold_first_audit(db, **kwargs):
            result = await original(db, **kwargs)
            if db is first_db and not first_audited.is_set():
                first_audited.set()
                await release_first.wait()
            return result

        monkeypatch.setattr(audit_helpers, "record_audit", hold_first_audit)

        async def run(db):
            count = await purge_expired(db)
            await db.commit()
            return count

        second_pid = await second_db.scalar(text("SELECT pg_backend_pid()"))
        first = asyncio.create_task(run(first_db))
        second = None
        try:
            await asyncio.wait_for(first_audited.wait(), timeout=5)
            second = asyncio.create_task(run(second_db))

            async def second_reaches_database():
                while not second.done():
                    if await observer.scalar(text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE pid=:pid AND NOT granted)"
                    ), {"pid": second_pid}):
                        return
                    await asyncio.sleep(0.01)

            await asyncio.wait_for(second_reaches_database(), timeout=5)
            assert second.done(), "second purge must skip already owned rows"
            assert second.result() == 0
        finally:
            release_first.set()
            await asyncio.wait_for(first, timeout=10)
            if second:
                await asyncio.wait_for(second, timeout=10)
        assert len(await assert_chain(observer)) == 3
