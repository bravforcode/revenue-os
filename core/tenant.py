"""
Multi-Tenant Isolation Layer
============================
Provides tenant context, middleware, and query filters for shared-instance
multi-tenant architecture (HR: tenant isolation).

Usage:
    # In API endpoints:
    from core.tenant import get_current_tenant, require_tenant
    tenant = require_tenant(tenant_id=...)
    rows = await db.execute(query.filter(tenant.filter(Model)))

    # In Celery tasks:
    from core.tenant import tenant_context
    with tenant_context(tenant_id="tenant_123"):
        result = await do_work()
"""

from __future__ import annotations

import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional, Type

from sqlalchemy import Select, and_
from sqlalchemy.ext.asyncio import AsyncSession


# ---------------------------------------------------------------------------
# Tenant context
# ---------------------------------------------------------------------------

@dataclass(frozen=True, slots=True)
class TenantContext:
    """Immutable snapshot of the current tenant context."""
    tenant_id: str
    name: str = ""
    plan: str = "free"  # free | pro | enterprise
    feature_flags: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def has_feature(self, feature: str) -> bool:
        return self.feature_flags.get(feature, False)


_current_tenant: ContextVar[Optional[TenantContext]] = ContextVar(
    "current_tenant", default=None
)


def get_current_tenant() -> Optional[TenantContext]:
    """Get the current tenant context from contextvars."""
    return _current_tenant.get()


def set_current_tenant(tenant: Optional[TenantContext]) -> None:
    """Set the current tenant context."""
    _current_tenant.set(tenant)


def require_tenant() -> TenantContext:
    """Get current tenant or raise if not set."""
    tenant = get_current_tenant()
    if tenant is None:
        raise RuntimeError("No tenant context set — use tenant_context() or set_tenant_header()")
    return tenant


def tenant_context(tenant_id: str, name: str = "", plan: str = "free",
                   feature_flags: Optional[dict[str, Any]] = None) -> TenantContext:
    """Create and set a tenant context (can be used as context manager)."""
    ctx = TenantContext(
        tenant_id=tenant_id,
        name=name,
        plan=plan,
        feature_flags=feature_flags or {},
    )
    set_current_tenant(ctx)
    return ctx


# ---------------------------------------------------------------------------
# Tenant-aware SQLAlchemy filter
# ---------------------------------------------------------------------------

_tenant_aware_models: set[str] = set()


def register_tenant_aware(model_class: Type) -> Type:
    """Mark a model as tenant-aware (must have tenant_id column)."""
    _tenant_aware_models.add(model_class.__tablename__)
    return model_class


def is_tenant_aware(table_name: str) -> bool:
    return table_name in _tenant_aware_models


def filter_by_tenant(query: Select, model: Type) -> Select:
    """Add tenant_id filter to a SQLAlchemy query if model is tenant-aware."""
    if hasattr(model, "tenant_id"):
        tenant = get_current_tenant()
        if tenant is not None:
            return query.where(model.tenant_id == tenant.tenant_id)
    return query


def set_tenant_on_instance(instance: Any, tenant_id: Optional[str] = None) -> None:
    """Set tenant_id on a model instance if it's tenant-aware."""
    if hasattr(instance, "tenant_id"):
        if tenant_id is None:
            tenant = get_current_tenant()
            if tenant is not None:
                tenant_id = tenant.tenant_id
        if tenant_id is not None:
            instance.tenant_id = tenant_id


# ---------------------------------------------------------------------------
# FastAPI dependency
# ---------------------------------------------------------------------------

async def get_tenant_from_request(
    request: Any,
) -> Optional[TenantContext]:
    """Extract tenant from X-Tenant-ID header or JWT claims."""
    # 1. Header
    tenant_id = request.headers.get("X-Tenant-ID")
    if tenant_id:
        # In production, look up tenant from DB/cache
        return TenantContext(
            tenant_id=tenant_id,
            name=f"Tenant {tenant_id}",
            plan="free",
        )

    # 2. JWT claims (set by auth middleware)
    user = getattr(request.state, "user", None)
    if user and isinstance(user, dict) and "tenant_id" in user:
        return TenantContext(
            tenant_id=user["tenant_id"],
            name=user.get("tenant_name", ""),
            plan=user.get("plan", "free"),
        )

    return None


# ---------------------------------------------------------------------------
# Tenant DB session helper
# ---------------------------------------------------------------------------

async def get_tenant_db(
    db: AsyncSession,
    tenant_id: Optional[str] = None,
) -> AsyncSession:
    """Wrap a DB session with tenant context for the duration of a request."""
    if tenant_id is None:
        tenant = get_current_tenant()
        if tenant:
            tenant_id = tenant.tenant_id

    if tenant_id:
        # Set session variable for RLS policies (PostgreSQL)
        await db.execute(
            __import__("sqlalchemy").text(
                "SET app.current_tenant = :tenant_id"
            ),
            {"tenant_id": tenant_id},
        )

    return db
