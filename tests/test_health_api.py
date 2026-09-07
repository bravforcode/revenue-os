"""
Tests for Health check API.
"""
from __future__ import annotations

import pytest
from unittest.mock import patch, AsyncMock


class TestHealthChecks:
    def test_check_env_healthy(self):
        from revenue_os.api.health import _check_env
        with patch("os.getenv", side_effect=lambda k, d=None: {
            "DATABASE_URL": "postgresql://test",
            "REDIS_URL": "redis://test",
        }.get(k, d)):
            result = _check_env()
            assert result["status"] == "healthy"
            assert result["missing_required"] == []

    def test_check_env_missing_required(self):
        from revenue_os.api.health import _check_env
        with patch("os.getenv", return_value=None):
            result = _check_env()
            assert result["status"] == "degraded"
            assert "DATABASE_URL" in result["missing_required"]

    @pytest.mark.asyncio
    async def test_check_database_unhealthy(self):
        from revenue_os.api.health import _check_database
        with patch("revenue_os.db.get_db_session", side_effect=Exception("DB down")):
            result = await _check_database()
            assert result["status"] == "unhealthy"
            assert "DB down" in result["error"]


# ── Phase 7+ /ready gate ─────────────────────────────────────────────


@pytest.fixture
async def client():
    """ASGI test client serving the real health router.

    NOTE (real-data audit): TestReadinessGate referenced a `client`
    fixture that was never defined, so both gate tests errored at
    setup since they were written. This fixture wires the REAL
    router (no mocks of the endpoint itself); tests patch only the
    individual _check_* functions.
    """
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient

    from revenue_os.api.health import router as health_router

    app = FastAPI()
    app.include_router(health_router)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


class TestReadinessGate:
    @pytest.mark.asyncio
    async def test_ready_returns_503_when_audit_chain_breaks(
        self, client, monkeypatch,
    ):
        """Audit chain break -> /ready fails-closed with 503."""
        from revenue_os.api import health as _h

        async def _broken_chain():
            return {"status": "unhealthy", "error": "audit chain break at row 7"}

        async def _ok_db():
            return {"status": "healthy", "latency_ms": 0.1}

        async def _ok_redis():
            return {"status": "healthy", "latency_ms": 0.1}

        def _ok_env():
            return {"status": "healthy", "missing_required": []}

        monkeypatch.setattr(_h, "_check_audit_chain", _broken_chain)
        monkeypatch.setattr(_h, "_check_database", _ok_db)
        monkeypatch.setattr(_h, "_check_redis", _ok_redis)
        monkeypatch.setattr(_h, "_check_env", _ok_env)

        r = await client.get("/ready")
        assert r.status_code == 503
        body = r.json()
        assert body["status"] == "not_ready"
        assert body["checks"]["audit_chain"]["status"] == "unhealthy"

    @pytest.mark.asyncio
    async def test_ready_returns_200_when_all_healthy(
        self, client, monkeypatch,
    ):
        from revenue_os.api import health as _h

        async def _ok_chain():
            return {"status": "healthy", "events_verified": 0}

        async def _ok_db():
            return {"status": "healthy", "latency_ms": 0.1}

        async def _ok_redis():
            return {"status": "healthy", "latency_ms": 0.1}

        def _ok_env():
            return {"status": "healthy", "missing_required": []}

        monkeypatch.setattr(_h, "_check_audit_chain", _ok_chain)
        monkeypatch.setattr(_h, "_check_database", _ok_db)
        monkeypatch.setattr(_h, "_check_redis", _ok_redis)
        monkeypatch.setattr(_h, "_check_env", _ok_env)
        # /ready also gates on alembic (5th check) — healthy here.
        monkeypatch.setattr(
            _h, "_check_alembic_head",
            lambda: {"status": "healthy", "current": "008", "head": ["008"]},
        )

        r = await client.get("/ready")
        assert r.status_code == 200
        assert r.json()["status"] == "ready"
