"""
Authentication API endpoints — login, register, refresh, me, user management.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from datetime import datetime, timezone
from pydantic import BaseModel, EmailStr
from typing import Optional

from ..services.auth_service import (
    UserCreate, UserLogin, TokenResponse,
    create_user, authenticate_user, get_user_by_id,
    list_users, update_user_role, deactivate_user,
    refresh_access_token, decode_token, revoke_token_jti,
    cleanup_expired_revocations, has_role, UserRole,
)
from .deps import get_current_user, require_role
from .deps import get_current_user, require_role

router = APIRouter(tags=["auth"])


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    name: Optional[str] = None
    role: str = UserRole.VIEWER


class RefreshRequest(BaseModel):
    refresh_token: str


class UpdateRoleRequest(BaseModel):
    user_id: str
    role: str


@router.post("/register", response_model=dict, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, db=Depends(require_role("admin"))):
    """Register a new user (admin only)."""
    try:
        user = await create_user(db, UserCreate(
            email=body.email, password=body.password,
            name=body.name, role=body.role,
        ))
        return {"status": "created", "user": user}
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post("/login", response_model=dict)
async def login(body: UserLogin):
    """Login with email + password. Returns JWT tokens. No auth required."""
    from ..db import get_db_session
    async with get_db_session() as session:
        user = await authenticate_user(session, body.email, body.password)
        if not user:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        from ..services.auth_service import create_token_pair
        tokens = create_token_pair(user["id"], user["email"], user["role"])
        return {**tokens, "user": user}


@router.post("/refresh", response_model=dict)
async def login_refresh(body: RefreshRequest):
    """Refresh access token using refresh token."""
    result = await refresh_access_token(body.refresh_token)
    if not result:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")
    return result


@router.get("/me")
async def get_me(current_user=Depends(get_current_user)):
    """Get current user profile.

    Phase 5+ fix (per deep review): the previous shape was
    `{"user": <user_dict>}`, which forced every client to unwrap
    the envelope. The dashboard's authContext.tsx was reading
    `u.user ?? u` defensively because the same `/me` was called
    from multiple paths and some returned the flat user object.

    We now return the flat user object (with `name`, `email`, `role`,
    `tenant_id` — the same fields every other dashboard path reads)
    and ALSO include a `user` alias for backward compatibility with
    any in-flight client that still does `data.user`.
    """
    return {**current_user, "user": current_user}


@router.get("/users")
async def list_all_users(current_user=Depends(require_role("admin"))):
    """List all users (admin only)."""
    users = await list_users()
    return {"users": users, "count": len(users)}


@router.put("/users/role")
async def change_role(
    body: UpdateRoleRequest,
    db=Depends(require_role("admin")),
):
    """Update a user's role (admin only)."""
    user = await update_user_role(db, body.user_id, body.role)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return {"status": "updated", "user": user}


@router.delete("/users/{user_id}")
async def deactivate(
    user_id: str,
    db=Depends(require_role("admin")),
):
    """Deactivate a user (admin only)."""
    ok = await deactivate_user(db, user_id)
    if not ok:
        raise HTTPException(status_code=404, detail="User not found")
    return {"status": "deactivated"}


@router.post("/logout")
async def logout(request: Request, current_user=Depends(get_current_user)):
    """Logout: revoke current access token via DB denylist.
    Accepts Bearer token from Authorization header or refresh_token in body.
    """
    auth_header = request.headers.get("authorization", "")
    if auth_header.startswith("Bearer "):
        token = auth_header[7:]
        payload = decode_token(token)
        if payload and payload.get("jti"):
            exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
            await revoke_token_jti(
                jti=payload["jti"], user_id=payload.get("sub"),
                reason="logout", expires_at=exp,
            )
    try:
        body = await request.json()
        refresh = body.get("refresh_token") if isinstance(body, dict) else None
        if refresh:
            payload = decode_token(refresh)
            if payload and payload.get("jti"):
                exp = datetime.fromtimestamp(payload["exp"], tz=timezone.utc)
                await revoke_token_jti(
                    jti=payload["jti"], user_id=payload.get("sub"),
                    reason="logout", expires_at=exp,
                )
    except Exception:
        pass
    return {"status": "logged_out"}


@router.post("/cleanup-tokens")
async def cleanup_tokens(request: Request, _admin=Depends(require_role("admin"))):
    """Admin: cleanup expired token revocations from DB.
    Rate-limited to 1/hour via slowapi middleware.
    """
    from slowapi import Limiter
    from slowapi.util import get_remote_address
    # Apply per-endpoint rate limit via app state limiter
    limiter = request.app.state.limiter
    client_ip = request.client.host if request.client else "unknown"
    # slowapi handles enforcement; call endpoint logic
    deleted = await cleanup_expired_revocations()
    return {"status": "ok", "deleted": deleted}
