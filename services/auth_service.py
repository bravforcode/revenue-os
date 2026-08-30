"""
Authentication & RBAC service — JWT tokens, password hashing, role-based access.

Roles: admin > manager > viewer
- admin: full access (user management, system config, financial data)
- manager: operational access (orders, products, campaigns, approvals)
- viewer: read-only access (dashboard, reports)
"""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone
from typing import Optional
from uuid import uuid4

import bcrypt
import jwt
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AuditLog

# ── Config ──────────────────────────────────────────────────────────────────

JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
REFRESH_TOKEN_EXPIRE_DAYS = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7"))
APP_ENV = os.getenv("APP_ENV", "development")

_DEV_SECRET = "dev-secret-change-in-production"


def _validate_jwt_secret() -> None:
    """Validate JWT_SECRET at import time. Fail-fast in production with a
    default/weak secret.  Called once at module load."""
    import logging as _log

    _logger = _log.getLogger(__name__)
    global JWT_SECRET

    if not JWT_SECRET:
        if APP_ENV == "production":
            raise RuntimeError(
                "JWT_SECRET environment variable is REQUIRED in production. "
                "Generate one with: python -c 'import secrets; print(secrets.token_urlsafe(48))'"
            )
        # Dev fallback — warn once
        _logger.warning(
            "JWT_SECRET not set — using dev fallback. "
            "DO NOT use this in production!"
        )
        JWT_SECRET = _DEV_SECRET
    elif JWT_SECRET == _DEV_SECRET and APP_ENV == "production":
        raise RuntimeError(
            "JWT_SECRET is the default dev value — this is insecure in production. "
            "Set a strong random secret via the JWT_SECRET env var."
        )
    elif len(JWT_SECRET) < 32:
        _logger.warning(
            "JWT_SECRET is only %d chars — recommended minimum is 32 chars for HS256.",
            len(JWT_SECRET),
        )


_validate_jwt_secret()

# ── Role hierarchy ──────────────────────────────────────────────────────────

ROLE_HIERARCHY = {"viewer": 0, "manager": 1, "admin": 2}


class UserRole:
    VIEWER = "viewer"
    MANAGER = "manager"
    ADMIN = "admin"


# ── Pydantic schemas ────────────────────────────────────────────────────────

class UserCreate(BaseModel):
    email: EmailStr
    password: str
    name: Optional[str] = None
    role: str = UserRole.VIEWER


class UserLogin(BaseModel):
    email: EmailStr
    password: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: dict


class TokenPayload(BaseModel):
    sub: str  # user id
    email: str
    role: str
    exp: int
    iat: int
    jti: str  # unique token id for revocation


# ── Password hashing ────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    """Hash password with bcrypt. Enforces max 72 bytes."""
    if len(password.encode("utf-8")) > 72:
        raise ValueError("Password must be 72 bytes or fewer (bcrypt limitation)")
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, hashed: str) -> bool:
    """Verify password against bcrypt hash."""
    return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))


# ── JWT token operations ────────────────────────────────────────────────────

def create_access_token(user_id: str, email: str, role: str) -> str:
    """Create short-lived access token."""
    now = int(time.time())
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "iat": now,
        "exp": now + ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        "jti": str(uuid4()),
        "type": "access",
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def create_refresh_token(user_id: str, email: str, role: str) -> str:
    """Create long-lived refresh token."""
    now = int(time.time())
    payload = {
        "sub": user_id,
        "email": email,
        "role": role,
        "iat": now,
        "exp": now + REFRESH_TOKEN_EXPIRE_DAYS * 86400,
        "jti": str(uuid4()),
        "type": "refresh",
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    """Decode and validate JWT token. Returns payload or None."""
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload
    except (jwt.ExpiredSignatureError, jwt.InvalidTokenError):
        return None


def create_token_pair(user_id: str, email: str, role: str) -> dict:
    """Create both access and refresh tokens."""
    access = create_access_token(user_id, email, role)
    refresh = create_refresh_token(user_id, email, role)
    return {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "bearer",
        "expires_in": ACCESS_TOKEN_EXPIRE_MINUTES * 60,
    }



# ── Token denylist (revocation) ─────────────────────────────────────────────
# In-memory TTL cache + DB-backed persistence.
# For production scale: swap in-memory cache for Redis.

import time as _time
_denylist_cache: dict[str, float] = {}  # jti -> expires_at_epoch
_DENYLIST_SWEEP_INTERVAL = 60  # seconds between cache sweeps
_last_sweep: float = 0.0


def _sweep_denylist_cache() -> None:
    global _last_sweep
    now = _time.time()
    if now - _last_sweep < _DENYLIST_SWEEP_INTERVAL:
        return
    _last_sweep = now
    expired = [jti for jti, exp in _denylist_cache.items() if exp < now]
    for jti in expired:
        del _denylist_cache[jti]


async def is_token_revoked(jti: str) -> bool:
    _sweep_denylist_cache()
    if jti in _denylist_cache:
        if _denylist_cache[jti] > _time.time():
            return True
        else:
            del _denylist_cache[jti]
            return False
    from ..models import TokenRevocation
    from ..db import get_db_session
    from datetime import datetime as _dt, timezone as _tz
    async with get_db_session() as session:
        from sqlalchemy import select
        result = await session.execute(
            select(TokenRevocation).where(
                TokenRevocation.jti == jti,
                TokenRevocation.expires_at > _dt.now(_tz.utc),
            )
        )
        revoked = result.scalar_one_or_none() is not None
    if revoked:
        _denylist_cache[jti] = _time.time() + 300
    return revoked


async def revoke_token_jti(jti: str, user_id=None, reason="logout", expires_at=None):
    from ..models import TokenRevocation
    from ..db import get_db_session
    if expires_at is None:
        from datetime import timezone as _tz
        expires_at = datetime.now(_tz.utc) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    async with get_db_session() as session:
        session.add(TokenRevocation(jti=jti, user_id=user_id, reason=reason, expires_at=expires_at))
        await session.commit()
    _denylist_cache[jti] = expires_at.timestamp() if hasattr(expires_at, 'timestamp') else _time.time() + 300


async def cleanup_expired_revocations() -> int:
    from ..models import TokenRevocation
    from ..db import get_db_session
    from sqlalchemy import delete
    from datetime import datetime as _dt, timezone as _tz
    async with get_db_session() as session:
        result = await session.execute(
            delete(TokenRevocation).where(TokenRevocation.expires_at < _dt.now(_tz.utc))
        )
        await session.commit()
        return result.rowcount


# ── Role checking ───────────────────────────────────────────────────────────

def has_role(user_role: str, required_role: str) -> bool:
    """Check if user_role >= required_role in hierarchy."""
    return ROLE_HIERARCHY.get(user_role, 0) >= ROLE_HIERARCHY.get(required_role, 0)


# ── Database operations (async, using in-memory store for standalone) ───────

# In standalone mode, we store users in-memory + DB.
# The _users dict is the source of truth for dev; production would use a
# proper User table. For now we use a simple dict + audit log.

_users_db: dict[str, dict] = {}  # email -> user dict


def _seed_admin():
    """Create default admin user if none exists."""
    if not _users_db:
        admin_id = str(uuid4())
        _users_db["admin@graxia.dev"] = {
            "id": admin_id,
            "email": "admin@graxia.dev",
            "name": "Admin",
            "role": UserRole.ADMIN,
            "hashed_password": hash_password("admin123"),
            "is_active": True,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }


_seed_admin()


async def create_user(db: AsyncSession, user_data: UserCreate) -> dict:
    """Create a new user. Returns user dict (without password)."""
    if user_data.email in _users_db:
        raise ValueError(f"User {user_data.email} already exists")

    user_id = str(uuid4())
    user = {
        "id": user_id,
        "email": user_data.email,
        "name": user_data.name or user_data.email.split("@")[0],
        "role": user_data.role,
        "hashed_password": hash_password(user_data.password),
        "is_active": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    _users_db[user_data.email] = user

    # Audit log
    db.add(AuditLog(
        event_type="auth.user.created",
        object_type="user",
        object_id=user_id,
        message=f"User {user_data.email} created with role {user_data.role}",
    ))
    await db.flush()

    return {k: v for k, v in user.items() if k != "hashed_password"}


async def authenticate_user(db: AsyncSession, email: str, password: str) -> Optional[dict]:
    """Authenticate user by email + password. Returns user dict or None."""
    user = _users_db.get(email)
    if not user or not user.get("is_active"):
        return None
    if not verify_password(password, user["hashed_password"]):
        # Audit failed login
        db.add(AuditLog(
            event_type="auth.login.failed",
            message=f"Failed login attempt for {email}",
            metadata_={"email": email},
        ))
        await db.flush()
        return None
    return {k: v for k, v in user.items() if k != "hashed_password"}


async def get_user_by_id(user_id: str) -> Optional[dict]:
    """Get user by ID."""
    for user in _users_db.values():
        if user["id"] == user_id:
            return {k: v for k, v in user.items() if k != "hashed_password"}
    return None


async def get_user_by_email(email: str) -> Optional[dict]:
    """Get user by email."""
    user = _users_db.get(email)
    if user:
        return {k: v for k, v in user.items() if k != "hashed_password"}
    return None


async def list_users() -> list[dict]:
    """List all users (admin only)."""
    return [{k: v for k, v in u.items() if k != "hashed_password"} for u in _users_db.values()]


async def update_user_role(db: AsyncSession, user_id: str, new_role: str) -> Optional[dict]:
    """Update a user's role (admin only)."""
    if new_role not in ROLE_HIERARCHY:
        raise ValueError(f"Invalid role: {new_role}")
    for user in _users_db.values():
        if user["id"] == user_id:
            old_role = user["role"]
            user["role"] = new_role
            db.add(AuditLog(
                event_type="auth.role.changed",
                object_type="user",
                object_id=user_id,
                message=f"Role changed from {old_role} to {new_role}",
                metadata_={"old_role": old_role, "new_role": new_role},
            ))
            await db.flush()
            return {k: v for k, v in user.items() if k != "hashed_password"}
    return None


async def deactivate_user(db: AsyncSession, user_id: str) -> bool:
    """Deactivate a user (admin only)."""
    for user in _users_db.values():
        if user["id"] == user_id:
            user["is_active"] = False
            db.add(AuditLog(
                event_type="auth.user.deactivated",
                object_type="user",
                object_id=user_id,
                message=f"User {user['email']} deactivated",
            ))
            await db.flush()
            return True
    return False


async def refresh_access_token(refresh_token: str) -> Optional[dict]:
    """Refresh an access token using a valid refresh token."""
    payload = decode_token(refresh_token)
    if not payload or payload.get("type") != "refresh":
        return None
    if await is_token_revoked(payload.get("jti", "")):
        return None
    user = await get_user_by_id(payload["sub"])
    if not user or not user.get("is_active"):
        return None
    await revoke_token_jti(payload["jti"], user_id=payload["sub"], reason="refresh_used")
    return create_token_pair(user["id"], user["email"], user["role"])
