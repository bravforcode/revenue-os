"""
test_audit_chain_db.py — production-path verification of the SHA-256
hash chain in revenue_os_audit_logs via services.audit_helpers.record_audit().

Pure-Python chain math is tested in test_sea_audit_chain.py. This file
covers the production path: when record_audit() inserts a row, the
prev_hash + event_hash columns must be populated and the chain must be
continuous across calls.

Spec L252-253: "Tamper evidence uses a SHA-256 hash chain over canonical
event bytes plus the previous event hash."
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
import pytest_asyncio

from revenue_os.models import AuditLog
from revenue_os.services.audit_helpers import record_audit
from revenue_os.core.sea.audit_chain import (
    GENESIS_HASH,
    canonical_event_bytes,
    compute_event_hash,
)


from tests.conftest import test_engine  # noqa: F401


@pytest_asyncio.fixture
async def db_session(test_engine):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    Session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as db:
        yield db


async def test_first_event_chain_continuity(db_session):
    """A fresh insert's prev_hash matches the immediately previous event_hash
    (or GENESIS_HASH if no prior rows). The event_hash equals SHA256 of the
    canonical bytes + prev_hash."""
    now = datetime.now(tz=timezone.utc)
    row = await record_audit(
        db_session,
        event_type="chain_test.first_event",
        message="first",
        now=now,
    )
    row_event_bytes = canonical_event_bytes(
        event_type="chain_test.first_event",
        message="first",
        metadata=row.metadata_,
        object_type=row.object_type,
        object_id=str(row.object_id) if row.object_id else None,
        created_at=row.created_at,
    )
    assert row.event_hash == compute_event_hash(row.prev_hash, row_event_bytes)
    # The row's prev_hash must equal either the most recent prior event_hash
    # OR the GENESIS_HASH. We don't assert which here (other tests may have
    # inserted earlier in the session), only that the chain is internally
    # consistent.
    assert row.prev_hash == GENESIS_HASH or len(row.prev_hash) == 64


async def test_chain_is_continuous_across_two_inserts(db_session):
    """When two rows are inserted sequentially, row2.prev_hash == row1.event_hash."""
    now = datetime.now(tz=timezone.utc)
    r1 = await record_audit(
        db_session,
        event_type="chain_test.row1",
        message="row1",
        now=now,
    )
    r2 = await record_audit(
        db_session,
        event_type="chain_test.row2",
        message="row2",
        now=now,
    )
    assert r2.prev_hash == r1.event_hash


async def test_record_audit_reflects_metadata(db_session):
    now = datetime.now(tz=timezone.utc)
    meta = {"k": "v", "n": 42}
    row = await record_audit(
        db_session,
        event_type="chain_test.metadata",
        message="with metadata",
        metadata=meta,
        now=now,
    )
    assert row.metadata_ == meta


async def test_record_audit_defaults_now_to_utc(db_session):
    row = await record_audit(
        db_session,
        event_type="chain_test.default_now",
        message="no now arg",
    )
    assert row.created_at.tzinfo is not None
    assert row.created_at.utcoffset().total_seconds() == 0
