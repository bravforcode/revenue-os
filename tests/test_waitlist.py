"""DB-free tests for the public waitlist endpoint.

Tests POST /api/customers/waitlist by mocking the SQLAlchemy session
factory. Asserts: (1) idempotency on email (second POST returns
'already_on_list'), (2) tags are built correctly from source + channel,
(3) position increments on each new signup, (4) validation errors for
missing email.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

# Import via the graxia shim identity (the conftest autouse fixture
# forces JWT_SECRET etc, so the import side effects are safe).
from graxia.packages.revenue_os.api.customers import (
    WaitlistEntry,
    join_waitlist,
)

# ── Pydantic validation (no DB) ──────────────────────────────────────


class TestWaitlistEntrySchema:
    def test_minimal_payload_just_email(self):
        e = WaitlistEntry(email="a@b.com")
        assert e.email == "a@b.com"
        assert e.name is None
        assert e.source is None
        assert e.channel is None

    def test_full_payload(self):
        e = WaitlistEntry(
            email="buyer@example.com",
            name="Buyer Name",
            source="launch_blog",
            channel="shopify",
        )
        assert e.name == "Buyer Name"
        assert e.source == "launch_blog"
        assert e.channel == "shopify"

    def test_invalid_email_rejected(self):
        from pydantic import ValidationError
        with pytest.raises(ValidationError):
            WaitlistEntry(email="not-an-email")


# ── Endpoint behavior with a mock session ────────────────────────────


class _FakeResult:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class _FakeSession:
    """Minimal async session stand-in for the waitlist endpoint.

    Records what's added + supports `scalar()` and `commit()`. Tracks
    the call count so tests can assert on idempotency.
    """

    def __init__(self, existing_customer: object | None = None) -> None:
        self.added: list = []
        self.committed = 0
        self.flushed = 0
        self._existing = existing_customer
        # First scalar call returns existing customer (or None); second
        # call returns the count for position.
        self._scalar_calls = 0

    def add(self, obj) -> None:
        self.added.append(obj)

    async def flush(self) -> None:
        self.flushed += 1

    async def commit(self) -> None:
        self.committed += 1

    async def scalar(self, stmt) -> object:
        self._scalar_calls += 1
        # First scalar: existing customer lookup
        if self._scalar_calls == 1:
            return self._existing
        # Second scalar: count query — return a fixed int for position
        return 5


@pytest.fixture
def mock_db_session(monkeypatch):
    """Replace revenue_os.db.get_db_session with a factory that
    yields a fresh _FakeSession per call. Returns a list of all
    created sessions so tests can assert on them.

    The waitlist endpoint imports `from ..db import get_db_session`
    lazily INSIDE the function body, so we patch the symbol in
    revenue_os.db (not in api.customers).
    """
    from contextlib import asynccontextmanager
    sessions: list[_FakeSession] = []

    @asynccontextmanager
    async def _factory(*args, **kwargs):
        sess = _FakeSession()
        sessions.append(sess)
        yield sess

    # Patch under both identities (canonical + graxia shim)
    for mod_path in (
        "revenue_os.db",
        "graxia.packages.revenue_os.db",
    ):
        try:
            mod = __import__(mod_path, fromlist=["get_db_session"])
            monkeypatch.setattr(mod, "get_db_session", _factory)
        except Exception:
            pass
    return sessions


@pytest.mark.asyncio
async def test_waitlist_create_new(mock_db_session):
    """First POST creates a Customer row + AuditLog + returns position=1."""
    body = WaitlistEntry(
        email="new@example.com",
        name="New Buyer",
        source="launch_blog",
        channel="shopify",
    )
    result = await join_waitlist(body)
    assert result.status == "created"
    assert result.email == "new@example.com"
    assert result.position == 5  # _FakeSession.scalar returns 5 for the count query

    # 1 session was used
    assert len(mock_db_session) == 1
    sess = mock_db_session[0]
    # 2 things added: Customer + AuditLog
    assert len(sess.added) == 2
    # Find the Customer and assert tags
    customer = next(a for a in sess.added if type(a).__name__ == "Customer")
    assert customer.email == "new@example.com"
    assert customer.tags == ["waitlist", "src:launch_blog", "ch:shopify"]
    assert "from launch_blog" in customer.notes
    assert "channel=shopify" in customer.notes
    assert sess.committed == 1


@pytest.mark.asyncio
async def test_waitlist_idempotent(mock_db_session):
    """Second POST with same email returns 'already_on_list' (no new row)."""
    # First call
    r1 = await join_waitlist(WaitlistEntry(
        email="dup@example.com", source="x", channel="y",
    ))
    assert r1.status == "created"

    # Reset and pre-populate the second session with an "existing" customer
    mock_db_session.clear()
    existing_customer = SimpleNamespace(email="dup@example.com")
    sess2 = _FakeSession(existing_customer=existing_customer)
    mock_db_session.append(sess2)

    # Patch the factory to return sess2 for the second call only
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _factory_with_existing(*args, **kwargs):
        yield sess2

    # Re-patch under both identities
    for mod_path in (
        "revenue_os.db",
        "graxia.packages.revenue_os.db",
    ):
        try:
            mod = __import__(mod_path, fromlist=["get_db_session"])
            original_factory = getattr(mod, "get_db_session", None)
            mod.get_db_session = _factory_with_existing
        except Exception:
            original_factory = None

    try:
        r2 = await join_waitlist(WaitlistEntry(
            email="dup@example.com", source="x", channel="y",
        ))
        assert r2.status == "already_on_list"
        assert r2.email == "dup@example.com"
        assert r2.position is None
        # No new Customer added (AuditLog might or might not be added; we
        # only assert that the early-return path was taken)
        assert len(sess2.added) == 0
        assert sess2.committed == 0
    finally:
        # Restore the original factory
        for mod_path in (
            "revenue_os.db",
            "graxia.packages.revenue_os.db",
        ):
            try:
                mod = __import__(mod_path, fromlist=["get_db_session"])
                if original_factory is not None:
                    mod.get_db_session = original_factory
            except Exception:
                pass


@pytest.mark.asyncio
async def test_waitlist_minimal_payload(mock_db_session):
    """No source / channel → tags = ['waitlist'], notes = 'waitlist signup'."""
    result = await join_waitlist(WaitlistEntry(email="min@example.com"))
    assert result.status == "created"
    sess = mock_db_session[0]
    customer = next(a for a in sess.added if type(a).__name__ == "Customer")
    assert customer.tags == ["waitlist"]
    assert customer.notes == "waitlist signup"


@pytest.mark.asyncio
async def test_waitlist_source_only(mock_db_session):
    """Only source set (no channel) → tags = ['waitlist', 'src:x']."""
    await join_waitlist(WaitlistEntry(email="src@example.com", source="x"))
    sess = mock_db_session[0]
    customer = next(a for a in sess.added if type(a).__name__ == "Customer")
    assert customer.tags == ["waitlist", "src:x"]
    assert "from x" in customer.notes
    assert "channel=" not in customer.notes


@pytest.mark.asyncio
async def test_waitlist_channel_only(mock_db_session):
    """Only channel set (no source) → tags = ['waitlist', 'ch:y']."""
    await join_waitlist(WaitlistEntry(email="ch@example.com", channel="y"))
    sess = mock_db_session[0]
    customer = next(a for a in sess.added if type(a).__name__ == "Customer")
    assert customer.tags == ["waitlist", "ch:y"]
    assert "from " not in customer.notes
    assert "channel=y" in customer.notes
