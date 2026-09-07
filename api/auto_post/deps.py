"""Persisted membership authorization; no request tenant header/body fallback."""
from fastapi import Depends, HTTPException
from sqlalchemy import select

from ...db import get_db_session
from ...models import TenantMembership
from ...services.auth_service import has_role
from ..deps import get_current_user


async def db_session():
    async with get_db_session() as db:
        yield db


async def tenant_access(user=Depends(get_current_user), db=Depends(db_session)):
    query = select(TenantMembership).where(TenantMembership.user_id == str(user["id"]))
    if user.get("tenant_id"):
        query = query.where(TenantMembership.tenant_id == user["tenant_id"])
    memberships = list((await db.scalars(query.limit(2))).all())
    if len(memberships) != 1 or memberships[0].tenant_id == "__legacy_unassigned__":
        raise HTTPException(403, "A single persisted tenant membership is required")
    membership = memberships[0]
    if not membership.tenant_id.strip():
        raise HTTPException(403, "Tenant membership is invalid")
    return {"tenant_id": membership.tenant_id, "user": user, "membership_role": membership.role}


def require_access(role):
    async def check(access=Depends(tenant_access)):
        membership_role = {"tenant_owner": "admin", "owner": "admin", "admin": "admin",
                           "manager": "manager", "editor": "manager", "viewer": "viewer"}.get(
                               access["membership_role"], "viewer")
        if not has_role(access["user"].get("role", "viewer"), role) or not has_role(membership_role, role):
            raise HTTPException(403, f"Requires tenant {role} role")
        return access
    return check
