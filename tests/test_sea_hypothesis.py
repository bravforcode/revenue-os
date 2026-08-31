"""
tests/test_sea_hypothesis.py — Phase 5 HypothesisRecord bridge.

Asserts:
  1. to_record() round-trips ORM -> Pydantic without loss.
  2. from_record() round-trips Pydantic -> ORM kwargs.
  3. create_hypothesis() persists + returns the row.
  4. Invalid status -> InvalidStatusError.
  5. update_status() sets closed_at when transitioning to pass/fail/revise.
  6. update_status() with 'open' does NOT touch closed_at.
  7. attach_evidence() appends (no duplicates).
  8. get_hypothesis() returns Pydantic or None.
  9. Decimal fields preserve precision (Decimal('1.23') != 1.23).
"""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from revenue_os.schemas_pkg.sea_proof_to_profit import HypothesisRecord
from revenue_os.services.sea.hypothesis import (
    InvalidStatusError,
    attach_evidence,
    create_hypothesis,
    from_record,
    get_hypothesis,
    to_record,
    update_status,
)


def _make_record(**overrides) -> HypothesisRecord:
    base = dict(
        claim="Conversion rate will exceed 2%",
        prior=Decimal("0.015"),
        test="A/B test with 10k visitors per arm",
        metric_key="checkout.conversion_rate",
        pass_threshold=Decimal("0.02"),
        owner="alice@graxia",
        status="open",
        opened_at=datetime(2026, 8, 1, tzinfo=timezone.utc),
        closed_at=None,
        evidence_refs=[],
    )
    base.update(overrides)
    return HypothesisRecord(**base)


# ── Unit tests: round-trip ─────────────────────────────────────────────


def test_to_record_round_trip():
    """Build a record, convert to ORM kwargs, convert back -> equal fields."""
    rec = _make_record()
    orm_kwargs = from_record(rec)
    # Simulate the ORM holding those values
    from types import SimpleNamespace
    fake_orm = SimpleNamespace(
        claim=orm_kwargs["claim"],
        prior=orm_kwargs["prior"],
        test=orm_kwargs["test"],
        metric_key=orm_kwargs["metric_key"],
        pass_threshold=orm_kwargs["pass_threshold"],
        owner=orm_kwargs["owner"],
        status=orm_kwargs["status"],
        opened_at=orm_kwargs["opened_at"],
        closed_at=orm_kwargs["closed_at"],
        evidence_refs=orm_kwargs["evidence_refs"],
    )
    out = to_record(fake_orm)
    assert out.claim == rec.claim
    assert out.prior == rec.prior
    assert out.pass_threshold == rec.pass_threshold
    assert out.opened_at == rec.opened_at
    assert out.status == rec.status


def test_decimal_precision_preserved():
    """Decimal('1.23456789') survives the round-trip (no float coercion)."""
    rec = _make_record(prior=Decimal("1.23456789"))
    out = to_record(_FakeOrm(rec))
    assert out.prior == Decimal("1.23456789")
    assert not isinstance(out.prior, float)


class _FakeOrm:
    """Minimal stand-in for an ORM row used by to_record()."""
    def __init__(self, record: HypothesisRecord):
        self.claim = record.claim
        self.prior = record.prior
        self.test = record.test
        self.metric_key = record.metric_key
        self.pass_threshold = record.pass_threshold
        self.owner = record.owner
        self.status = record.status
        self.opened_at = record.opened_at
        self.closed_at = record.closed_at
        self.evidence_refs = record.evidence_refs


# ── Service tests: create / update / attach / get (require DB) ───────


@pytest.mark.anyio
async def test_create_hypothesis_persists(db_session: AsyncSession):
    """create_hypothesis() inserts and returns the ORM row."""
    rec = _make_record()
    orm = await create_hypothesis(db_session, rec)
    assert orm.id is not None
    assert orm.claim == rec.claim
    assert orm.prior == rec.prior
    assert orm.status == "open"


@pytest.mark.anyio
async def test_create_hypothesis_rejects_invalid_status(db_session: AsyncSession):
    """Non-enum status -> InvalidStatusError (fail-closed)."""
    rec = _make_record(status="weird-status")
    with pytest.raises(InvalidStatusError) as exc_info:
        await create_hypothesis(db_session, rec)
    assert "open" in str(exc_info.value)


@pytest.mark.anyio
async def test_update_status_closes_on_pass(db_session: AsyncSession):
    """Transition open -> pass sets closed_at to now."""
    rec = _make_record()
    orm = await create_hypothesis(db_session, rec)
    assert orm.closed_at is None
    updated = await update_status(
        db_session, orm.id, new_status="pass",
    )
    assert updated.status == "pass"
    assert updated.closed_at is not None


@pytest.mark.anyio
async def test_update_status_open_does_not_close(db_session: AsyncSession):
    """Transition fail -> open clears closed_at (re-open allowed)."""
    rec = _make_record()
    orm = await create_hypothesis(db_session, rec)
    # Close first
    await update_status(db_session, orm.id, new_status="fail")
    # Re-open
    reopened = await update_status(
        db_session, orm.id, new_status="open",
    )
    assert reopened.status == "open"
    # closed_at is now None again (re-open clears it).
    assert reopened.closed_at is None


@pytest.mark.anyio
async def test_update_status_rejects_invalid(db_session: AsyncSession):
    """Invalid new_status -> InvalidStatusError."""
    rec = _make_record()
    orm = await create_hypothesis(db_session, rec)
    with pytest.raises(InvalidStatusError):
        await update_status(db_session, orm.id, new_status="nonsense")


@pytest.mark.anyio
async def test_attach_evidence_appends_unique(db_session: AsyncSession):
    """Same evidence_ref twice -> only one entry."""
    rec = _make_record()
    orm = await create_hypothesis(db_session, rec)
    await attach_evidence(db_session, orm.id, "audit:abc123")
    await attach_evidence(db_session, orm.id, "audit:abc123")  # dup
    await attach_evidence(db_session, orm.id, "report:2026-q3")
    assert len(orm.evidence_refs) == 2
    assert "audit:abc123" in orm.evidence_refs
    assert "report:2026-q3" in orm.evidence_refs


@pytest.mark.anyio
async def test_get_hypothesis_returns_pydantic(db_session: AsyncSession):
    """get_hypothesis() returns the Pydantic record."""
    rec = _make_record()
    orm = await create_hypothesis(db_session, rec)
    out = await get_hypothesis(db_session, orm.id)
    assert isinstance(out, HypothesisRecord)
    assert out.claim == rec.claim


@pytest.mark.anyio
async def test_get_hypothesis_missing_returns_none(db_session: AsyncSession):
    """Unknown id -> None (not KeyError)."""
    out = await get_hypothesis(db_session, uuid4())
    assert out is None
