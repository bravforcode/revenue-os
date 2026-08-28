"""
Tests for multi-tenant isolation layer.
"""
from __future__ import annotations

import pytest
from unittest.mock import MagicMock, AsyncMock

from graxia.packages.revenue_os.core.tenant import (
    TenantContext,
    get_current_tenant,
    set_current_tenant,
    require_tenant,
    tenant_context,
    filter_by_tenant,
    set_tenant_on_instance,
    get_tenant_from_request,
    is_tenant_aware,
    register_tenant_aware,
)
from graxia.packages.revenue_os.services.auth_service import _seed_admin


@pytest.fixture(autouse=True)
def _clean_tenant():
    """Reset tenant context between tests."""
    set_current_tenant(None)
    yield
    set_current_tenant(None)


class TestTenantContext:
    """Test TenantContext dataclass."""

    def test_create_context(self):
        ctx = TenantContext(tenant_id="t1", name="Store A", plan="pro")
        assert ctx.tenant_id == "t1"
        assert ctx.name == "Store A"
        assert ctx.plan == "pro"
        assert ctx.feature_flags == {}

    def test_context_is_frozen(self):
        ctx = TenantContext(tenant_id="t1")
        with pytest.raises(AttributeError):
            ctx.tenant_id = "t2"  # type: ignore

    def test_has_feature_true(self):
        ctx = TenantContext(tenant_id="t1", feature_flags={"multi_channel": True})
        assert ctx.has_feature("multi_channel") is True

    def test_has_feature_false(self):
        ctx = TenantContext(tenant_id="t1")
        assert ctx.has_feature("multi_channel") is False

    def test_has_feature_unknown(self):
        ctx = TenantContext(tenant_id="t1", feature_flags={})
        assert ctx.has_feature("nonexistent") is False


class TestTenantContextVar:
    """Test ContextVar-based tenant context management."""

    def test_set_and_get(self):
        ctx = TenantContext(tenant_id="t1")
        set_current_tenant(ctx)
        result = get_current_tenant()
        assert result is not None
        assert result.tenant_id == "t1"

    def test_get_none_when_not_set(self):
        result = get_current_tenant()
        assert result is None

    def test_clear(self):
        ctx = TenantContext(tenant_id="t1")
        set_current_tenant(ctx)
        set_current_tenant(None)
        result = get_current_tenant()
        assert result is None

    def test_require_tenant_raises_when_missing(self):
        with pytest.raises(RuntimeError, match="No tenant context"):
            require_tenant()

    def test_require_tenant_succeeds(self):
        ctx = TenantContext(tenant_id="t1")
        set_current_tenant(ctx)
        result = require_tenant()
        assert result.tenant_id == "t1"


class TestTenantContextManager:
    """Test the tenant_context convenience function."""

    def test_creates_and_sets(self):
        ctx = tenant_context(tenant_id="t_abc", name="My Store", plan="enterprise")
        assert ctx.tenant_id == "t_abc"
        assert ctx.name == "My Store"
        assert ctx.plan == "enterprise"
        assert get_current_tenant() is ctx

    def test_with_feature_flags(self):
        ctx = tenant_context(
            tenant_id="t1",
            feature_flags={"ads": True, "analytics": False},
        )
        assert ctx.has_feature("ads") is True
        assert ctx.has_feature("analytics") is False

    def test_overwrites_previous(self):
        tenant_context(tenant_id="t1")
        tenant_context(tenant_id="t2")
        current = get_current_tenant()
        assert current.tenant_id == "t2"


class TestFilterByTenant:
    """Test SQLAlchemy query filtering."""

    def test_filter_with_tenant(self):
        ctx = TenantContext(tenant_id="store_42")
        set_current_tenant(ctx)

        # Create a mock model with tenant_id
        mock_model = MagicMock()
        mock_model.tenant_id = "store_42"

        query = MagicMock()
        query.where.return_value = "filtered_query"

        result = filter_by_tenant(query, mock_model)
        assert result == "filtered_query"
        query.where.assert_called_once()

    def test_filter_without_tenant(self):
        """When no tenant is set, query passes through unchanged."""
        query = MagicMock()
        result = filter_by_tenant(query, MagicMock(tenant_id="x"))
        assert result is query
        query.where.assert_not_called()

    def test_filter_non_tenant_model(self):
        """Models without tenant_id are passed through."""
        ctx = TenantContext(tenant_id="t1")
        set_current_tenant(ctx)

        mock_model = MagicMock(spec=[])  # No tenant_id attribute
        query = MagicMock()
        result = filter_by_tenant(query, mock_model)
        assert result is query
        query.where.assert_not_called()


class TestSetTenantOnInstance:
    """Test setting tenant_id on model instances."""

    def test_set_from_context(self):
        ctx = TenantContext(tenant_id="t_99")
        set_current_tenant(ctx)

        instance = MagicMock()
        instance.tenant_id = None  # Model has the attribute
        set_tenant_on_instance(instance)
        assert instance.tenant_id == "t_99"

    def test_set_explicit_tenant(self):
        instance = MagicMock()
        set_tenant_on_instance(instance, tenant_id="explicit_tenant")
        assert instance.tenant_id == "explicit_tenant"

    def test_no_tenant_when_no_context(self):
        instance = MagicMock()
        instance.tenant_id = "original"
        set_tenant_on_instance(instance)
        assert instance.tenant_id == "original"  # Unchanged

    def test_non_tenant_model(self):
        """Instances without tenant_id should not crash."""
        instance = MagicMock(spec=[])  # No tenant_id
        set_tenant_on_instance(instance, tenant_id="t1")  # Should not raise


class TestRegisterTenantAware:
    """Test tenant-aware model registration."""

    def test_register_and_check(self):
        class FakeModel:
            __tablename__ = "fake_table"

        register_tenant_aware(FakeModel)
        assert is_tenant_aware("fake_table") is True

    def test_non_registered(self):
        assert is_tenant_aware("unknown_table") is False


class TestGetTenantFromRequest:
    """Test FastAPI request-based tenant extraction."""

    @pytest.mark.asyncio
    async def test_from_header(self):
        request = MagicMock()
        request.headers = {"X-Tenant-ID": "hdr_tenant"}
        request.state.user = None
        result = await get_tenant_from_request(request)
        assert result is not None
        assert result.tenant_id == "hdr_tenant"

    @pytest.mark.asyncio
    async def test_from_jwt_claims(self):
        request = MagicMock()
        request.headers = {}
        request.state.user = {"tenant_id": "jwt_tenant", "tenant_name": "JWT Store", "plan": "pro"}
        result = await get_tenant_from_request(request)
        assert result is not None
        assert result.tenant_id == "jwt_tenant"
        assert result.plan == "pro"

    @pytest.mark.asyncio
    async def test_no_tenant(self):
        request = MagicMock()
        request.headers = {}
        request.state.user = None
        result = await get_tenant_from_request(request)
        assert result is None

    @pytest.mark.asyncio
    async def test_header_takes_precedence(self):
        """Header should take precedence over JWT claims."""
        request = MagicMock()
        request.headers = {"X-Tenant-ID": "header_tenant"}
        request.state.user = {"tenant_id": "jwt_tenant"}
        result = await get_tenant_from_request(request)
        assert result.tenant_id == "header_tenant"
