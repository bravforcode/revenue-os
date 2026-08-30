"""
FastAPI dependencies for authentication and role-based access control.

Usage:
    @router.get("/protected")
    async def protected(user=Depends(get_current_user)):
        ...

    @router.get("/admin-only")
    async def admin_only(user=Depends(require_role("admin"))):
        ...
"""
from __future__ import annotations

from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from ..services.auth_service import decode_token, get_user_by_id, has_role, is_token_revoked

# HTTPBearer extracts Bearer token from Authorization header
bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> dict:
    """Extract and validate current user from JWT Bearer token.

    Returns user dict with id, email, role, name.
    Raises 401 if token is missing, invalid, or expired.

    Spec L256-260 + L240-244: in APP_ENV ∈ {staging, production}, missing
    auth configuration fails startup (handled in services/auth_service.py).
    No development-mode auth bypass is accepted in deployed environments.
    """
    if credentials is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing authentication token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    token = credentials.credentials
    payload = decode_token(token)
    
    if payload is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    
    if payload.get("type") != "access":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
        )
    
    # --- Denylist check (multi-worker safe via Redis) ---
    jti = payload.get("jti")
    if jti:
        try:
            revoked = await is_token_revoked(jti)
        except Exception:
            # Graceful degradation: if DB/Redis unavailable for denylist
            # check, allow request. Primary auth (JWT signature + expiry)
            # is already validated above. Denylist is defense-in-depth.
            revoked = False
        if revoked:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token has been revoked",
                headers={"WWW-Authenticate": "Bearer"},
            )

    user = await get_user_by_id(payload["sub"])
    if not user or not user.get("is_active"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found or deactivated",
        )
    
    return user


def require_role(required_role: str):
    """Dependency factory that requires a minimum role level.
    
    Usage:
        @router.get("/admin")
        async def admin_only(user=Depends(require_role("admin"))):
            ...
    
    Role hierarchy: viewer < manager < admin
    """
    async def _check(current_user: dict = Depends(get_current_user)) -> dict:
        user_role = current_user.get("role", "viewer")
        if not has_role(user_role, required_role):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Requires role {required_role} or higher (you have {user_role})",
            )
        return current_user
    return _check


async def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
) -> Optional[dict]:
    """Optional auth — returns user if token present and valid, None otherwise."""
    if credentials is None:
        return None
    try:
        return await get_current_user(credentials)
    except HTTPException:
        return None
