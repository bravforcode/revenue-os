"""
api/sea/auth.py — Phase 5 real-auth wire for the SEA surface.

Replaces the Phase 3+4 stub `get_sea_tenant()` (api/sea/diagnostics.py)
with one that delegates to the real `api.deps.get_current_user` and
`services.auth_service.get_tenant_for_user`.

The Phase 4 stub had a known limitation: importing `from ..services.auth_service`
in a module at api/sea/ triggers a 3-level relative import
(`api/sea/..services` = 2 levels up, then `auth_service`) that fails
pytest collection. This module fixes it by using the revenue_os.* shim:

    from revenue_os.api.deps import get_current_user
    from revenue_os.services.auth_service import get_tenant_for_user

which resolve through `graxia/packages/revenue_os/__init__.py`'s
identity-pinning shim and work both in pytest and uvicorn.

Two surfaces are exposed:
  - get_sea_tenant (FastAPI dependency, used by endpoints)
  - resolve_sea_tenant_for_user (helper for tests; bypasses the bearer
    scheme and accepts a user dict directly)

Mock mode (no Authorization header): falls back to a single hardcoded
tenant so dev DBs and tests that don't have a JWT can still exercise
the SEA surface. This matches the Phase 4 stub contract.
"""
from __future__ import annotations

import os
from typing import Optional

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

try:
    from revenue_os.services.auth_service import get_tenant_for_user
except Exception:  # non-pytest execution context
    try:
        from services.auth_service import get_tenant_for_user
    except Exception:
        # Module identity is unavailable (e.g. test stub). Fall back to
        # importing by attribute through the API deps module instead,
        # which lazy-loads auth_service only when needed.
        from revenue_os.api.deps import get_current_user as _gcu  # noqa
        def get_tenant_for_user(user_id):  # type: ignore[no-redef]
            return None  # dev-mock returns None; caller decides


# Bearer scheme for the Authorization header. auto_error=False so we
# can fall back to the dev-mock tenant in non-prod envs.
_bearer = HTTPBearer(auto_error=False)

# Same hardcoded tenant the Phase 4 stub returned. Keeps the dev DB
# path working when the Authorization header is absent.
_DEV_MOCK_TENANT = {
    "tenant_id": "t-internal-proof",
    "tenant_name": "Internal Proof Tenant",
    "plan": "internal",
    "source": "dev-mock",
}


def _is_production() -> bool:
    """True only when APP_ENV is staging or production. Dev = permissive."""
    return os.getenv("APP_ENV", "development").lower() in {"staging", "production"}


def _dev_mock_disabled() -> bool:
    """Honour the explicit opt-out for the dev-mock fallback.

    SEA_MOCK_TENANT_DISABLED=1 forces production-style 401s even in
    development. Useful for tests that need to assert auth wiring.
    """
    return os.getenv("SEA_MOCK_TENANT_DISABLED", "").strip() in {"1", "true", "yes"}


async def resolve_sea_tenant_for_user(user: dict) -> dict:
    """Resolve a tenant dict for an already-authenticated user.

    Returns the tenant tuple from auth_service + minimal metadata.
    Raises 403 if the user has no tenant (membership missing).
    """
    user_id = user.get("id") or user.get("user_id")
    if not user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="user identity missing id claim",
        )
    resolved = get_tenant_for_user(str(user_id))
    if resolved is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="user has no tenant membership",
        )
    tenant_id, tenant_name, plan = resolved
    return {
        "tenant_id": tenant_id,
        "tenant_name": tenant_name,
        "plan": plan,
        "user_id": str(user_id),
        "source": "auth-service",
    }


async def get_sea_tenant(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
) -> dict:
    """FastAPI dependency: returns the tenant dict for the current request.

    Auth flow:
      1. If Authorization: Bearer <token> is present, validate the JWT
         and resolve the tenant via auth_service.get_tenant_for_user.
      2. If absent and (dev OR not SEA_MOCK_TENANT_DISABLED), return
         the dev-mock tenant so the dev DB / tests can exercise the
         surface without a JWT.
      3. Otherwise (production + no token), return 401.
    """
    if credentials is not None and credentials.credentials:
        # Lazy import: keep this module importable even if the auth
        # stack has a transient failure (e.g. JWT_SECRET unset in
        # isolated unit tests).
        try:
            from revenue_os.api.deps import get_current_user
        except Exception as exc:  # pragma: no cover
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"auth deps unavailable: {exc}",
            ) from exc
        user = await get_current_user(credentials=credentials)
        return await resolve_sea_tenant_for_user(user)

    # No token.
    if _is_production() or _dev_mock_disabled():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return dict(_DEV_MOCK_TENANT)


__all__ = [
    "get_sea_tenant",
    "resolve_sea_tenant_for_user",
]
