"""
Revenue OS Test Configuration
Pytest fixtures and test database setup
"""
import pytest
import pytest_asyncio
import asyncio
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    create_async_engine,
    AsyncSession,
    async_sessionmaker,
)
from sqlalchemy.pool import NullPool
from sqlalchemy import text

from graxia.database import Base
import os


# Test database URL (use separate test database)
def _get_test_database_url():
    """Get test database URL from env or construct from default."""
    explicit = os.getenv("TEST_DATABASE_URL")
    if explicit:
        from sqlalchemy.engine import make_url
        name = make_url(explicit).database or ""
        if name != "revenue_os_test" and not name.startswith("revenue_os_suite_test_"):
            raise RuntimeError("TEST_DATABASE_URL must name a dedicated Revenue OS test database")
        return explicit
    url = os.getenv("DATABASE_URL")
    if url:
        return url.rsplit("/", 1)[0] + "/revenue_os_test"
    return "postgresql+asyncpg://graxia:graxia@localhost:5432/revenue_os_test"

TEST_DATABASE_URL = _get_test_database_url()


@pytest_asyncio.fixture(scope="session", loop_scope="session")
async def test_engine():
    """Create test database engine."""
    engine = create_async_engine(
        TEST_DATABASE_URL,
        echo=False,
        poolclass=NullPool,  # Disable connection pooling for tests
    )

    # Create all tables
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    yield engine

    # Drop all tables after tests. Pre-existing FK cycle between revenue_os_ai_drafts
    # and revenue_os_approvals (unnamed constraints) makes metadata drop_all raise
    # CircularDependencyError — the test DB is ephemeral, so swallow the failure and
    # let tables persist (per-test deletes keep isolation; create_all is idempotent).
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
    except Exception:
        pass
    await engine.dispose()


@pytest.fixture(scope="function")
async def db_session(test_engine) -> AsyncGenerator[AsyncSession, None]:
    """
    Create a fresh database session for each test.

    NOTE: services in this package commit internally (order/fulfillment/email/...),
    so the session must NOT be wrapped in a single outer transaction — commits inside
    the test would close it. Instead: clean slate per test (delete all rows), then
    yield a plain session; rollback at teardown as a safety net.
    """
    # Create session factory
    async_session_maker = async_sessionmaker(
        test_engine,
        class_=AsyncSession,
        expire_on_commit=False,
    )

    async with async_session_maker() as session:
        # Clean slate: delete all rows (children first via reversed dependency order)
        for table in reversed(Base.metadata.sorted_tables):
            await session.execute(table.delete())
        await session.commit()
        yield session
        # Safety net: discard anything the test left uncommitted
        await session.rollback()


@pytest.fixture
def sample_product_data():
    """Sample product data for tests."""
    return {
        "name": "Test Product",
        "slug": "test-product",
        "price_cents": 9900,
        "description": "A test product for unit tests",
    }


@pytest.fixture
def sample_customer_data():
    """Sample customer data for tests."""
    return {
        "email": "test@example.com",
        "name": "Test Customer",
    }


@pytest.fixture
def sample_order_data():
    """Sample order data for tests."""
    return {
        "platform": "stripe",
        "platform_order_id": "test_order_001",
        "customer_email": "test@example.com",
        "amount_cents": 9900,
    }


@pytest.fixture
def sample_lead_data():
    """Sample lead data for tests."""
    return {
        "email": "lead@example.com",
        "name": "Test Lead",
        "source": "organic_search",
        "score": 50,
    }


@pytest.fixture
def sample_campaign_data():
    """Sample campaign data for tests."""
    return {
        "name": "Test Campaign",
        "slug": "test-campaign",
        "objective": "lead_to_sale",
        "budget_cents": 100000,  # 1000 THB
        "target_revenue_cents": 500000,  # 5000 THB
    }


@pytest.fixture
def mock_resend_client():
    """Mock Resend API client for email tests."""
    class MockResendClient:
        class Emails:
            async def send(self, data):
                """Mock email send."""
                return {
                    "id": "mock_resend_id_123",
                    "status": "sent",
                }

        def __init__(self):
            self.emails = self.Emails()

    return MockResendClient()


@pytest.fixture
def mock_anthropic_client():
    """Mock Anthropic API client for AI tests."""
    class MockMessage:
        def __init__(self, content):
            self.content = [type('obj', (object,), {'text': content})]
            self.usage = type('obj', (object,), {
                'input_tokens': 100,
                'output_tokens': 200,
            })

    class MockMessages:
        async def create(self, **kwargs):
            """Mock message creation."""
            return MockMessage("Mock AI response")

    class MockAnthropicClient:
        def __init__(self):
            self.messages = MockMessages()

    return MockAnthropicClient()


# ─────────────────────────────────────────────────────────────────────
# Process-singleton reset (defense-in-depth)
# ─────────────────────────────────────────────────────────────────────
#
# Several SEA modules expose module-level singletons:
#   - revenue_os.api.sea.payments._quota (PaymentQuotaTracker)
#   - revenue_os.services.sea.outbox_fanout._subscribers
#   - revenue_os.services.sea.secrets._BACKEND
#
# These are shared across the WHOLE test process. Other test files
# (notably test_sea_resilience.py:test_quota_tracker_concurrent_*)
# hammer them from worker threads. Without a global reset before each
# test, a previous test's state leaks into the next one and causes
# order-dependent failures (e.g. test_sea_stripe_webhook seeing a
# saturated quota tracker after the resilience smoke).
#
# We import lazily inside the fixture to avoid forcing the full SEA
# stack on collections that don't need it (e.g. test_admin_auth).
# ─────────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _reset_sea_singletons(monkeypatch):
    """Reset all SEA module-level singletons + force dev mock secrets.

    Several SEA modules expose module-level singletons:
      - revenue_os.api.sea.payments._quota (PaymentQuotaTracker)
      - revenue_os.services.sea.outbox_fanout._subscribers
      - revenue_os.services.sea.secrets._BACKEND

    These are shared across the WHOLE test process. Other test files
    (notably test_sea_resilience.py:test_quota_tracker_concurrent_*)
    hammer them from worker threads. Without a global reset before
    each test, a previous test's state leaks into the next one and
    causes order-dependent failures (e.g. test_sea_stripe_webhook
    seeing a saturated quota tracker after the resilience smoke).

    We import lazily inside the fixture to avoid forcing the full SEA
    stack on collections that don't need it (e.g. test_admin_auth).

    Additionally, we force a known set of secrets to PLACEHOLDER
    values so tests run identically regardless of the host shell's
    environment (the dev machine may have a real STRIPE_WEBHOOK_SECRET
    set for a different app, which would break the Stripe webhook
    mock mode here).
    """
    # 0. Force mock secrets BEFORE any module-level env reads.
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_xxx")
    monkeypatch.setenv("SHOPIFY_API_KEY", "")
    monkeypatch.setenv("SHOPIFY_API_SECRET", "")
    monkeypatch.setenv("VAULT_ADDR", "")
    monkeypatch.setenv("VAULT_TOKEN", "")

    # 1. PaymentQuotaTracker (api/sea/payments.py)
    try:
        from revenue_os.api.sea.payments import get_quota_tracker
        get_quota_tracker().reset()
    except (ImportError, AttributeError):
        pass
    # 1b. Same tracker under the graxia alias identity (served copy).
    try:
        from graxia.packages.revenue_os.api.sea.payments import (
            get_quota_tracker as _graxia_get_tracker,
        )
        _graxia_get_tracker().reset()
    except (ImportError, AttributeError):
        pass

    # 2. Outbox subscriber registry (services/sea/outbox_fanout.py)
    try:
        from revenue_os.services.sea.outbox_fanout import reset_subscribers
        reset_subscribers()
    except (ImportError, AttributeError):
        pass

    # 3. Secrets backend (services/sea/secrets.py)
    try:
        from revenue_os.services.sea.secrets import reset_backend
        reset_backend()
    except (ImportError, AttributeError):
        pass

    # 4. Phase 7+: in-memory memberships store must not leak between tests.
    try:
        from revenue_os.services import auth_service
        auth_service.reset_memberships_db()
    except (ImportError, AttributeError):
        pass

    # 5. Prod hardening: in-memory denylist fallback must not leak
    # between tests (both module identities).
    try:
        from revenue_os.services import auth_service as _as_canon
        _as_canon._denylist_memory.clear()
    except (ImportError, AttributeError):
        pass
    try:
        from graxia.packages.revenue_os.services import auth_service as _as_shim
        _as_shim._denylist_memory.clear()
    except (ImportError, AttributeError):
        pass

    yield
    # No teardown reset — the autouse re-runs on the next test.


async def _make_write_request_for_test(db, *, action: str = "shopify.product_price_draft"):
    """Insert a WriteApproval (consumed) + WriteRequest pair for retry tests.

    Returns the request_id as a string. The caller is responsible for
    cleanup (the db_session fixture deletes rows at the end of the test).
    Used by tests/test_sea_write_publisher.py retry tests.
    """
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4
    from revenue_os.models import WriteApproval, WriteRequest
    from revenue_os.services.sea.write_approvals import create_approval

    tenant_id = "t-retry-test"
    approval = await create_approval(
        db,
        tenant_id=tenant_id,
        requester="alice@graxia",
        approver_1="bob@graxia",
        approver_2="carol@graxia",
        action=action,
        payload={"product_id": "1", "variant_id": "2", "new_price": "10.00"},
    )
    request_id = str(uuid4())
    row = WriteRequest(
        id=request_id,
        tenant_id=tenant_id,
        action=action,
        approval_id=approval.approval_id,
        payload={"product_id": "1", "variant_id": "2", "new_price": "10.00"},
        status="pending",
    )
    db.add(row)
    await db.commit()
    return request_id
