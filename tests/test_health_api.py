"""
Tests for Health check API.
"""
from __future__ import annotations

import pytest
from unittest.mock import patch, AsyncMock


class TestHealthChecks:
    def test_check_env_healthy(self):
        from graxia.packages.revenue_os.api.health import _check_env
        with patch("os.getenv", side_effect=lambda k, d=None: {
            "DATABASE_URL": "postgresql://test",
            "REDIS_URL": "redis://test",
        }.get(k, d)):
            result = _check_env()
            assert result["status"] == "healthy"
            assert result["missing_required"] == []

    def test_check_env_missing_required(self):
        from graxia.packages.revenue_os.api.health import _check_env
        with patch("os.getenv", return_value=None):
            result = _check_env()
            assert result["status"] == "degraded"
            assert "DATABASE_URL" in result["missing_required"]

    @pytest.mark.asyncio
    async def test_check_database_unhealthy(self):
        from graxia.packages.revenue_os.api.health import _check_database
        with patch("graxia.packages.revenue_os.db.get_db_session", side_effect=Exception("DB down")):
            result = await _check_database()
            assert result["status"] == "unhealthy"
            assert "DB down" in result["error"]
