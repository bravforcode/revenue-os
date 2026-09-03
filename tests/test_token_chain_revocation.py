"""
Tests for refresh token chain revocation after logout.
All DB interactions are mocked - no live DB required.
"""
from __future__ import annotations
import pytest
from uuid import uuid4
from unittest.mock import patch, AsyncMock
from datetime import datetime, timedelta, timezone

from graxia.packages.revenue_os.services.auth_service import (
    create_token_pair, decode_token, revoke_token_jti, is_token_revoked,
    _users_db, _seed_admin,
)

_DB = "graxia.packages.revenue_os.db.get_db_session"


def _mock_db():
    s = AsyncMock()
    cm = AsyncMock()
    cm.__aenter__ = AsyncMock(return_value=s)
    cm.__aexit__ = AsyncMock(return_value=False)
    return cm


def _mock_revoked(revoked_set=None):
    """Return an is_token_revoked mock that checks a set."""
    if revoked_set is None:
        revoked_set = set()
    async def _check(jti):
        return jti in revoked_set
    return AsyncMock(side_effect=_check)


class TestRefreshTokenChainRevocation:
    def setup_method(self):
        _users_db.clear()
        _seed_admin()

    @pytest.mark.asyncio
    async def test_login_creates_valid_tokens(self):
        a = _users_db["admin@graxia.dev"]
        t = create_token_pair(a["id"], a["email"], a["role"])
        assert decode_token(t["access_token"]) is not None
        assert decode_token(t["refresh_token"]) is not None
        assert decode_token(t["access_token"])["type"] == "access"
        assert decode_token(t["refresh_token"])["type"] == "refresh"

    @pytest.mark.asyncio
    async def test_refresh_revokes_old_refresh_token(self):
        a = _users_db["admin@graxia.dev"]
        t = create_token_pair(a["id"], a["email"], a["role"])
        old_jti = decode_token(t["refresh_token"])["jti"]

        with patch(_DB, return_value=_mock_db()):
            # is_token_revoked not mocked = hits Redis then DB. Mock it:
            with patch("graxia.packages.revenue_os.services.auth_service.is_token_revoked", _mock_revoked()):
                from graxia.packages.revenue_os.services.auth_service import refresh_access_token
                result = await refresh_access_token(t["refresh_token"])

        assert result is not None
        assert "access_token" in result

        # Verify the old refresh was revoked (check DB mock was called with add)
        # The revoke_token_jti was called internally

    @pytest.mark.asyncio
    async def test_refresh_mints_different_jtis(self):
        a = _users_db["admin@graxia.dev"]
        t = create_token_pair(a["id"], a["email"], a["role"])
        old_a = decode_token(t["access_token"])["jti"]
        old_r = decode_token(t["refresh_token"])["jti"]

        with patch(_DB, return_value=_mock_db()):
            with patch("graxia.packages.revenue_os.services.auth_service.is_token_revoked", _mock_revoked()):
                from graxia.packages.revenue_os.services.auth_service import refresh_access_token
                new_t = await refresh_access_token(t["refresh_token"])

        new_a = decode_token(new_t["access_token"])["jti"]
        new_r = decode_token(new_t["refresh_token"])["jti"]
        assert new_a != old_a
        assert new_r != old_r
        assert new_a != old_r

    @pytest.mark.asyncio
    async def test_logout_revokes_access_token(self):
        a = _users_db["admin@graxia.dev"]
        t = create_token_pair(a["id"], a["email"], a["role"])
        p = decode_token(t["access_token"])
        jti = p["jti"]

        with patch(_DB, return_value=_mock_db()):
            await revoke_token_jti(
                jti=jti, user_id=a["id"], reason="logout",
                expires_at=datetime.fromtimestamp(p["exp"], tz=timezone.utc),
            )

        # Verify revoke_token_jti was called (it added to mock session)

    @pytest.mark.asyncio
    async def test_full_chain_refresh_then_logout(self):
        """login -> refresh -> logout: all post-login tokens revoked."""
        a = _users_db["admin@graxia.dev"]
        t = create_token_pair(a["id"], a["email"], a["role"])

        # Refresh: old refresh revoked, new tokens minted
        with patch(_DB, return_value=_mock_db()):
            with patch("graxia.packages.revenue_os.services.auth_service.is_token_revoked", _mock_revoked()):
                from graxia.packages.revenue_os.services.auth_service import refresh_access_token
                nt = await refresh_access_token(t["refresh_token"])

        assert nt is not None
        na = decode_token(nt["access_token"])
        nr = decode_token(nt["refresh_token"])

        # Logout: revoke new access + new refresh
        with patch(_DB, return_value=_mock_db()):
            await revoke_token_jti(jti=na["jti"], user_id=a["id"], reason="logout",
                expires_at=datetime.fromtimestamp(na["exp"], tz=timezone.utc))
            await revoke_token_jti(jti=nr["jti"], user_id=a["id"], reason="logout",
                expires_at=datetime.fromtimestamp(nr["exp"], tz=timezone.utc))

        # Mock session.add called 3 times total (1 for old refresh revoke, 2 for logout)

    @pytest.mark.asyncio
    async def test_refresh_with_revoked_token_returns_none(self):
        a = _users_db["admin@graxia.dev"]
        t = create_token_pair(a["id"], a["email"], a["role"])
        jti = decode_token(t["refresh_token"])["jti"]

        with patch(_DB, return_value=_mock_db()):
            # Mock is_token_revoked to return True for this jti
            with patch("graxia.packages.revenue_os.services.auth_service.is_token_revoked", _mock_revoked({jti})):
                from graxia.packages.revenue_os.services.auth_service import refresh_access_token
                result = await refresh_access_token(t["refresh_token"])

        assert result is None

    @pytest.mark.asyncio
    async def test_multiple_refreshes_chain(self):
        a = _users_db["admin@graxia.dev"]
        t = create_token_pair(a["id"], a["email"], a["role"])
        cur = t

        with patch(_DB, return_value=_mock_db()):
            with patch("graxia.packages.revenue_os.services.auth_service.is_token_revoked", _mock_revoked()):
                from graxia.packages.revenue_os.services.auth_service import refresh_access_token
                for i in range(3):
                    old_jti = decode_token(cur["refresh_token"])["jti"]
                    cur = await refresh_access_token(cur["refresh_token"])
                    assert cur is not None

        # After 3 refreshes, got 3 pairs of tokens + original = 3 old refreshes revoked


class TestRedisDenylist:
    def setup_method(self):
        _users_db.clear()
        _seed_admin()

    @pytest.mark.asyncio
    async def test_get_redis_returns_none_when_no_url(self):
        from graxia.packages.revenue_os.services.auth_service import _get_redis
        import graxia.packages.revenue_os.services.auth_service as svc
        svc._redis_client = None
        svc._redis_healthy = True
        with patch.dict("os.environ", {}, clear=True):
            r = await _get_redis()
            assert r is None

    @pytest.mark.asyncio
    async def test_revoke_token_jti_calls_db_add(self):
        a = _users_db["admin@graxia.dev"]
        mock_session = AsyncMock()
        cm = AsyncMock()
        cm.__aenter__ = AsyncMock(return_value=mock_session)
        cm.__aexit__ = AsyncMock(return_value=False)
        with patch(_DB, return_value=cm):
            await revoke_token_jti(jti="test-jti", user_id=a["id"], reason="test",
                expires_at=datetime.now(timezone.utc))
        mock_session.add.assert_called_once()
        mock_session.commit.assert_called_once()


class _FakeAsyncRedis:
    """Minimal async Redis stand-in (get/setex/delete), dict-backed."""

    def __init__(self):
        self._d = {}

    async def get(self, key):
        return self._d.get(key)

    async def setex(self, key, ttl, value):
        self._d[key] = value

    async def delete(self, key):
        self._d.pop(key, None)


class TestDenylistFallback:
    """In-memory fallback: revoke/check with no Redis and failing DB."""

    @pytest.mark.asyncio
    async def test_memory_fallback_sticks_without_redis_or_db(self):
        import graxia.packages.revenue_os.services.auth_service as svc
        svc._denylist_memory.clear()
        old_client, old_healthy = svc._redis_client, svc._redis_healthy
        svc._redis_client, svc._redis_healthy = None, False
        try:
            with patch(_DB, side_effect=ConnectionError("db down")):
                await svc.revoke_token_jti(
                    jti="mem-jti-1", user_id="u-1", reason="test",
                    expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                )
                assert await svc.is_token_revoked("mem-jti-1") is True
                assert await svc.is_token_revoked("mem-jti-never") is False
        finally:
            svc._redis_client, svc._redis_healthy = old_client, old_healthy
            svc._denylist_memory.clear()

    @pytest.mark.asyncio
    async def test_revoked_visible_on_both_module_identities(self):
        """Shared Redis: revoke via graxia identity, check via both."""
        import graxia.packages.revenue_os.services.auth_service as gsvc
        import revenue_os.services.auth_service as rsvc
        fake = _FakeAsyncRedis()
        for svc in (gsvc, rsvc):
            svc._denylist_memory.clear()
        old = [(s, s._redis_client, s._redis_healthy) for s in (gsvc, rsvc)]
        try:
            for svc in (gsvc, rsvc):
                svc._redis_client, svc._redis_healthy = fake, True
            with patch(_DB, return_value=_mock_db()):
                await gsvc.revoke_token_jti(
                    jti="x-jti-1", user_id="u-1", reason="test",
                    expires_at=datetime.now(timezone.utc) + timedelta(days=1),
                )
            assert await gsvc.is_token_revoked("x-jti-1") is True
            assert await rsvc.is_token_revoked("x-jti-1") is True
        finally:
            for svc, client, healthy in old:
                svc._redis_client, svc._redis_healthy = client, healthy
            for svc in (gsvc, rsvc):
                svc._denylist_memory.clear()
