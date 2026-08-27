"""
Authentication API endpoints — login, register, refresh, me, user management.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from typing import Optional

from ..services.auth_service import (
    UserCreate, UserLogin, TokenResponse,
    create_user, authenticate_user, get_user_by_id,
    list_users, update_user_role, deactivate_user,
    refresh_access_token, decode_token, has_role, UserRole,
)
from .deps import get_current_user, require_role

router = APIRouter(prefix="/api/auth", tags=["auth"])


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
async def login(body: UserLogin, db=Depends(get_current_user.__wrapped__)):
    """Login with email + password. Returns JWT tokens."""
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
    """Get current user profile."""
    return {"user": current_user}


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
