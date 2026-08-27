"""
Tests for Auth + RBAC system.
"""
from __future__ import annotations

import pytest
from unittest.mock import patch, MagicMock
from uuid import uuid4

# ── Unit tests (no DB required) ─────────────────────────────────────────────

from graxia.packages.revenue_os.services.auth_service import (
    hash_password, verify_password, create_token_pair, decode_token,
    has_role, UserRole, ROLE_HIERARCHY, _users_db, _seed_admin,
    create_access_token, create_refresh_token,
)


class TestPasswordHashing:
    def test_hash_and_verify(self):
        hashed = hash_password("testpass123")
        assert verify_password("testpass123", hashed)
        assert not verify_password("wrongpass", hashed)

    def test_different_hashes(self):
        h1 = hash_password("samepass")
        h2 = hash_password("samepass")
        assert h1 != h2  # bcrypt uses random salt

    def test_empty_password(self):
        hashed = hash_password("")
        assert verify_password("", hashed)


class TestJWTTokens:
    def test_create_and_decode_access_token(self):
        token = create_access_token("user-1", "test@test.com", "admin")
        payload = decode_token(token)
        assert payload is not None
        assert payload["sub"] == "user-1"
        assert payload["email"] == "test@test.com"
        assert payload["role"] == "admin"
        assert payload["type"] == "access"

    def test_create_and_decode_refresh_token(self):
        token = create_refresh_token("user-1", "test@test.com", "viewer")
        payload = decode_token(token)
        assert payload is not None
        assert payload["type"] == "refresh"

    def test_token_pair(self):
        tokens = create_token_pair("user-1", "test@test.com", "manager")
        assert "access_token" in tokens
        assert "refresh_token" in tokens
        assert tokens["token_type"] == "bearer"
        assert tokens["expires_in"] > 0

    def test_invalid_token(self):
        assert decode_token("invalid.token.here") is None

    def test_expired_token(self):
        import jwt, time
        from graxia.packages.revenue_os.services.auth_service import JWT_SECRET, JWT_ALGORITHM
        payload = {
            "sub": "user-1", "email": "test@test.com", "role": "viewer",
            "iat": int(time.time()) - 7200,
            "exp": int(time.time()) - 3600,  # expired 1 hour ago
            "jti": str(uuid4()), "type": "access",
        }
        token = jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)
        assert decode_token(token) is None


class TestRoleHierarchy:
    def test_admin_can_do_manager(self):
        assert has_role("admin", "manager")

    def test_admin_can_do_viewer(self):
        assert has_role("admin", "viewer")

    def test_manager_can_do_viewer(self):
        assert has_role("manager", "viewer")

    def test_viewer_cannot_do_manager(self):
        assert not has_role("viewer", "manager")

    def test_viewer_cannot_do_admin(self):
        assert not has_role("viewer", "admin")

    def test_same_role(self):
        assert has_role("viewer", "viewer")
        assert has_role("admin", "admin")

    def test_all_roles_defined(self):
        assert UserRole.VIEWER in ROLE_HIERARCHY
        assert UserRole.MANAGER in ROLE_HIERARCHY
        assert UserRole.ADMIN in ROLE_HIERARCHY


class TestSeedAdmin:
    def test_seed_creates_admin(self):
        _users_db.clear()
        _seed_admin()
        assert "admin@graxia.dev" in _users_db
        admin = _users_db["admin@graxia.dev"]
        assert admin["role"] == UserRole.ADMIN
        assert admin["is_active"] is True
        assert verify_password("admin123", admin["hashed_password"])

    def test_seed_idempotent(self):
        _users_db.clear()
        _seed_admin()
        _seed_admin()  # second call should not overwrite
        assert len(_users_db) == 1
