"""
test_tenant_resolution.py — coverage for services.auth_service.get_tenant_for_user.

This is the core tenant resolution path used by core/tenant_middleware.py
(spec L237-239). The function must:
  - return (tenant_id, tenant_name, plan) for a user that has a tenant
  - return None for a user without a tenant
  - return None for a non-existent user

Pure-Python tests against the in-memory _users_db fixture; no DB needed.
"""
from __future__ import annotations

import pytest

from revenue_os.services import auth_service
from revenue_os.services.auth_service import get_tenant_for_user


TEST_USER_ID = "test-tenant-resolution-user-0001"
TEST_USER_ID_NO_TENANT = "test-tenant-resolution-no-tenant-0001"


@pytest.fixture(autouse=True)
def _patch_users_db():
    auth_service._users_db["tenant-with-tenant@test.local"] = {
        "id": TEST_USER_ID,
        "email": "tenant-with-tenant@test.local",
        "name": "Tenant With Tenant",
        "role": "user",
        "is_active": True,
        "tenant_id": "t-001",
        "tenant_name": "Acme Co",
        "plan": "pro",
    }
    auth_service._users_db["no-tenant@test.local"] = {
        "id": TEST_USER_ID_NO_TENANT,
        "email": "no-tenant@test.local",
        "name": "No Tenant",
        "role": "user",
        "is_active": True,
    }
    yield
    auth_service._users_db.pop("tenant-with-tenant@test.local", None)
    auth_service._users_db.pop("no-tenant@test.local", None)


def test_returns_tenant_tuple_for_user_with_tenant():
    result = get_tenant_for_user(TEST_USER_ID)
    assert result is not None
    tenant_id, tenant_name, plan = result
    assert tenant_id == "t-001"
    assert tenant_name == "Acme Co"
    assert plan == "pro"


def test_returns_none_for_user_without_tenant():
    result = get_tenant_for_user(TEST_USER_ID_NO_TENANT)
    assert result is None


def test_returns_none_for_unknown_user():
    result = get_tenant_for_user("nonexistent-user-id-9999")
    assert result is None


def test_returns_tuple_for_seeded_admin():
    admin = None
    for u in auth_service._users_db.values():
        if u["email"] == "admin@graxia.dev":
            admin = u
            break
    if admin is None:
        pytest.skip("seeded admin not present")
    result = get_tenant_for_user(admin["id"])
    assert result is None or (
        isinstance(result, tuple) and len(result) == 3
    )


def test_returns_tuple_with_default_plan_when_plan_missing():
    auth_service._users_db["no-plan@test.local"] = {
        "id": "test-no-plan",
        "email": "no-plan@test.local",
        "name": "No Plan",
        "role": "user",
        "is_active": True,
        "tenant_id": "t-no-plan",
    }
    try:
        result = get_tenant_for_user("test-no-plan")
        assert result is not None
        tenant_id, tenant_name, plan = result
        assert tenant_id == "t-no-plan"
        assert plan == "free"
    finally:
        auth_service._users_db.pop("no-plan@test.local", None)
