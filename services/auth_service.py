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
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import bcrypt
import jwt
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AuditLog, User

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
    name: str | None = None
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


def decode_token(token: str) -> dict | None:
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



# -- Token denylist (revocation) --
# Redis-backed denylist for multi-worker safety.
# Falls back to DB-only when Redis is unavailable.

import logging as _log

_denylist_logger = _log.getLogger(__name__ + '.denylist')

# Redis client (lazy init, optional)
_redis_client = None
_redis_healthy = True

# In-memory denylist fallback: jti -> expiry epoch seconds. Covers the
# both-down case (no Redis AND no DB): revoke sticks locally and reads
# hit locally. Per-process only — Redis/DB remain the cross-process
# truth. Entries are lazily purged on read; also pruned by
# cleanup_expired_revocations() cadence via normal DB path.
_denylist_memory: dict[str, float] = {}


def _denylist_memory_purge(now: float | None = None) -> None:
    """Drop expired entries from the in-memory fallback (lazy GC)."""
    at = now if now is not None else time.time()
    expired = [j for j, exp in _denylist_memory.items() if exp <= at]
    for j in expired:
        _denylist_memory.pop(j, None)


async def _get_redis():
    global _redis_client, _redis_healthy
    if _redis_client is not None:
        return _redis_client
    if not _redis_healthy:
        return None
    try:
        import redis.asyncio as aioredis
        redis_url = os.getenv('REDIS_URL')
        if not redis_url:
            _redis_healthy = False
            _denylist_logger.debug('No REDIS_URL set, denylist will use DB only')
            return None
        _redis_client = aioredis.from_url(
            redis_url, decode_responses=True,
            socket_connect_timeout=2, socket_timeout=2,
        )
        await _redis_client.ping()
        _denylist_logger.info('Denylist Redis connected: %s', redis_url)
        return _redis_client
    except Exception as exc:
        _denylist_logger.warning('Denylist Redis unavailable: %s', exc)
        _redis_client = None
        _redis_healthy = False
        return None


async def is_token_revoked(jti):
    # Fast path 0: in-memory fallback (both-down case + zero-latency hit).
    _denylist_memory_purge()
    if jti and _denylist_memory.get(jti, 0) > time.time():
        return True
    # Fast path: Redis
    r = await _get_redis()
    if r is not None:
        try:
            val = await r.get(f'revoke:{jti}')
            if val is not None:
                return True
            neg = await r.get(f'revoke_ok:{jti}')
            if neg is not None:
                return False
        except Exception:
            pass

    # Slow path: DB (graceful degradation: on connectivity failure
    # fall back to the in-memory result so callers see a bool, never
    # an exception — api/deps.py already treats False as fail-open).
    from datetime import datetime as _dt

    from ..db import get_db_session
    from ..models import TokenRevocation
    try:
        async with get_db_session() as session:
            result = await session.execute(
                select(TokenRevocation).where(
                    TokenRevocation.jti == jti,
                    TokenRevocation.expires_at > _dt.now(UTC),
                )
            )
            revoked = result.scalar_one_or_none() is not None
    except Exception as exc:
        _denylist_logger.warning('Denylist DB unavailable: %s', exc)
        return False

    if r is not None:
        try:
            if revoked:
                await r.setex(f'revoke:{jti}', 300, '1')
            else:
                await r.setex(f'revoke_ok:{jti}', 60, '1')
        except Exception:
            pass
    return revoked


async def revoke_token_jti(jti, user_id=None, reason='logout', expires_at=None):
    from ..db import get_db_session
    from ..models import TokenRevocation
    if expires_at is None:
        expires_at = datetime.now(UTC) + timedelta(days=REFRESH_TOKEN_EXPIRE_DAYS)
    # In-memory fallback first: sticks even when DB+Redis are both down.
    try:
        _denylist_memory[jti] = expires_at.timestamp()
    except Exception:
        pass
    try:
        async with get_db_session() as session:
            session.add(TokenRevocation(jti=jti, user_id=user_id, reason=reason, expires_at=expires_at))
            await session.commit()
    except Exception as exc:
        _denylist_logger.warning('Denylist DB write failed, memory-only: %s', exc)

    r = await _get_redis()
    if r is not None:
        try:
            ttl = max(1, int((expires_at - datetime.now(UTC)).total_seconds()))
            await r.setex(f'revoke:{jti}', min(ttl, 86400), '1')
            await r.delete(f'revoke_ok:{jti}')
        except Exception:
            pass



# ── Role checking ───────────────────────────────────────────────────────────


async def cleanup_expired_revocations():
    """Delete expired TokenRevocation rows. Returns count deleted."""
    from datetime import datetime as _dt

    from sqlalchemy import delete

    from ..db import get_db_session
    from ..models import TokenRevocation
    async with get_db_session() as session:
        result = await session.execute(
            delete(TokenRevocation).where(TokenRevocation.expires_at < _dt.now(UTC))
        )
        await session.commit()
        return result.rowcount
def has_role(user_role: str, required_role: str) -> bool:
    """Check if user_role >= required_role in hierarchy."""
    return ROLE_HIERARCHY.get(user_role, 0) >= ROLE_HIERARCHY.get(required_role, 0)


# ── Database operations (async, using in-memory store for standalone) ───────

# User persistence (migration 008): the DB row (models.User) is the source
# of truth across restarts; _users_db remains as a read-through cache.
# Rules:
#   - Reads check the dict first (fast path; every existing test only
#     touches the dict, so they keep passing unchanged), then fall back
#     to a DB query and hydrate the dict on hit.
#   - Writes update the dict AND upsert the DB row in the same session.
#   - _load_users_from_db() hydrates the dict at boot (called by the
#     startup bootstrap in api/main.py).

_users_db: dict[str, dict] = {}  # email -> user dict


def _user_row_to_dict(row: User) -> dict:
    """Convert a User ORM row to the canonical user dict shape."""
    return {
        "id": str(row.id),
        "email": row.email,
        "name": row.name or row.email.split("@")[0],
        "role": row.role,
        "hashed_password": row.hashed_password,
        "is_active": bool(row.is_active),
        "tenant_id": row.tenant_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


async def _load_users_from_db(db: AsyncSession) -> int:
    """Hydrate _users_db from the User table. Returns rows loaded.

    Called once at startup so accounts survive process restarts.
    Never raises — a missing table (pre-008 DB) just loads zero rows
    and the dict keeps whatever the test seeds put there.
    """
    try:
        result = await db.execute(select(User))
        n = 0
        for row in result.scalars().all():
            d = _user_row_to_dict(row)
            _users_db[d["email"]] = d
            n += 1
        return n
    except Exception as exc:
        _denylist_logger.warning("user hydration from DB failed: %s", exc)
        return 0


# Phase 7+: in-memory membership store. Key: (tenant_id, user_id).
# Value: dict with id, tenant_id, user_id, role, created_at, updated_at.
# This is a CRUD store (mutable). The DB-backed version is in models.py
# as TenantMembership; the in-memory store is the test seam.
_memberships_db: dict[tuple[str, str], dict] = {}


def reset_memberships_db() -> None:
    """Clear the in-memory membership store. Test helper."""
    _memberships_db.clear()


def create_membership(
    *, tenant_id: str, user_id: str, role: str,
) -> dict:
    """Idempotent insert: same (tenant_id, user_id) returns existing row.

    Returns a copy of the membership dict so callers cannot mutate
    the internal store by reference.
    """
    key = (tenant_id, user_id)
    if key in _memberships_db:
        return dict(_memberships_db[key])
    from datetime import UTC, datetime
    row = {
        "id": str(uuid4()),
        "tenant_id": tenant_id,
        "user_id": user_id,
        "role": role,
        "created_at": datetime.now(tz=UTC).isoformat(),
        "updated_at": datetime.now(tz=UTC).isoformat(),
    }
    _memberships_db[key] = row
    return dict(row)


def list_memberships_for_tenant(tenant_id: str) -> list[dict]:
    """Return all memberships for a tenant (in-memory lookup)."""
    return [
        dict(v) for k, v in _memberships_db.items() if k[0] == tenant_id
    ]


def get_tenant_owner_email(tenant_id: str) -> str | None:
    """Return the email of the user with role='tenant_owner' for the tenant.

    The lookup walks _memberships_db (in-memory) for tests + the dev DB.
    In production this is replaced by a SQL query against
    models.TenantMembership; the function signature stays the same.

    Returns None when:
      - No tenant_owner membership exists for the tenant
      - The membership's user_id is not in _users_db (orphan membership)
    """
    for (tid, uid), membership in _memberships_db.items():
        if tid != tenant_id:
            continue
        if membership.get("role") != "tenant_owner":
            continue
        # Find the user's email in _users_db.
        for user_email, user in _users_db.items():
            if user.get("id") == uid:
                return str(user_email)
        # Orphan: user_id in membership but not in _users_db.
        return None
    return None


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
            "created_at": datetime.now(UTC).isoformat(),
        }


_seed_admin()


async def create_user(db: AsyncSession, user_data: UserCreate) -> dict:
    """Create a new user. Returns user dict (without password).

    Writes the dict cache AND upserts the DB row in the same session,
    so the account survives process restarts.
    """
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
        "created_at": datetime.now(UTC).isoformat(),
    }
    _users_db[user_data.email] = user

    # Persist the row (upsert by email so a re-seed after a dict wipe
    # cannot create a duplicate unique violation). The row reuses the
    # SAME id as the dict entry — otherwise get_user_by_id() can never
    # find it after a restart.
    from uuid import UUID as _UUID

    existing = await db.scalar(select(User).where(User.email == user_data.email))
    if existing is None:
        db.add(User(
            id=_UUID(user_id),
            email=user_data.email,
            name=user["name"],
            hashed_password=user["hashed_password"],
            role=user_data.role,
            is_active=True,
        ))
    else:
        existing.hashed_password = user["hashed_password"]
        existing.role = user_data.role
        existing.is_active = True
        existing.name = user["name"]
        user["id"] = str(existing.id)

    # Audit log
    db.add(AuditLog(
        event_type="auth.user.created",
        object_type="user",
        object_id=user_id,
        message=f"User {user_data.email} created with role {user_data.role}",
    ))
    await db.flush()

    return {k: v for k, v in user.items() if k != "hashed_password"}


async def authenticate_user(db: AsyncSession, email: str, password: str) -> dict | None:
    """Authenticate user by email + password. Returns user dict or None.

    Dict fast path first; DB fallback hydrates the dict (covers fresh
    boots where the dict is empty but the row exists).
    """
    user = _users_db.get(email)
    if user is None:
        row = await db.scalar(select(User).where(User.email == email))
        if row is None:
            return None
        user = _user_row_to_dict(row)
        _users_db[email] = user
    if not user.get("is_active"):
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


async def get_user_by_id(user_id: str) -> dict | None:
    """Get user by ID. Dict fast path, DB fallback (own session)."""
    for user in _users_db.values():
        if user["id"] == user_id:
            return {k: v for k, v in user.items() if k != "hashed_password"}
    from uuid import UUID as _UUID

    from ..db import get_db_session
    try:
        async with get_db_session() as session:
            row = await session.scalar(select(User).where(User.id == _UUID(user_id)))
    except Exception:
        return None
    if row is None:
        return None
    d = _user_row_to_dict(row)
    _users_db[d["email"]] = d
    return {k: v for k, v in d.items() if k != "hashed_password"}


# Spec L237-239: tenant ownership MUST be resolved from a server-side
# membership table, not from a JWT claim or a client header. Phase 0 ships
# a minimal lookup against the in-memory user store; Phase 1+ extends this
# to a real membership table once the user model grows a `tenant_id` field.
#
# Returns (tenant_id, tenant_name, plan) or None when the user has no tenant.
def get_tenant_for_user(user_id: str) -> tuple[str, str, str] | None:
    """Server-side tenant resolution. The JWT carries only the user identity;
    the tenant comes from this function. Empty result means no tenant context
    — the middleware will then reject any request that asserted X-Tenant-Id.
    """
    user = None
    for u in _users_db.values():
        if u["id"] == user_id:
            user = u
            break
    if user is None:
        return None
    tenant_id = user.get("tenant_id")
    if not tenant_id:
        return None
    return (
        tenant_id,
        user.get("tenant_name", f"Tenant {tenant_id}"),
        user.get("plan", "free"),
    )


async def get_user_by_email(email: str) -> dict | None:
    """Get user by email. Dict fast path, DB fallback (own session)."""
    user = _users_db.get(email)
    if user:
        return {k: v for k, v in user.items() if k != "hashed_password"}
    from ..db import get_db_session
    try:
        async with get_db_session() as session:
            row = await session.scalar(select(User).where(User.email == email))
    except Exception:
        return None
    if row is None:
        return None
    d = _user_row_to_dict(row)
    _users_db[email] = d
    return {k: v for k, v in d.items() if k != "hashed_password"}


async def list_users() -> list[dict]:
    """List all users (admin only)."""
    return [{k: v for k, v in u.items() if k != "hashed_password"} for u in _users_db.values()]


async def update_user_role(db: AsyncSession, user_id: str, new_role: str) -> dict | None:
    """Update a user's role (admin only). Writes dict + DB row."""
    if new_role not in ROLE_HIERARCHY:
        raise ValueError(f"Invalid role: {new_role}")
    for user in _users_db.values():
        if user["id"] == user_id:
            old_role = user["role"]
            user["role"] = new_role
            row = await db.scalar(select(User).where(User.email == user["email"]))
            if row is not None:
                row.role = new_role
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
    """Deactivate a user (admin only). Writes dict + DB row."""
    for user in _users_db.values():
        if user["id"] == user_id:
            user["is_active"] = False
            row = await db.scalar(select(User).where(User.email == user["email"]))
            if row is not None:
                row.is_active = False
            db.add(AuditLog(
                event_type="auth.user.deactivated",
                object_type="user",
                object_id=user_id,
                message=f"User {user['email']} deactivated",
            ))
            await db.flush()
            return True
    return False


async def refresh_access_token(refresh_token: str) -> dict | None:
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
