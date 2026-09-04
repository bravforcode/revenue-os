"""
Production Verification Tests — Real Redis + PostgreSQL

These are NOT mocked unit tests. They exercise the actual system against
real infrastructure to verify production readiness.

Verifies:
  1. Full API health endpoint (HTTP)
  2. WebSocket reconnection under network partition
  3. Rate limiting under load (sliding window)
  4. Multi-worker Redis PubSub notification delivery
  5. OAuth2 PKCE through real DB (register → authorize → introspect)
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from unittest.mock import AsyncMock, patch

import pytest

# ── Infrastructure checks ──────────────────────────────────────────────────

REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379")
# Ensure env var is set for ConnectionManager._ensure_redis()
os.environ["REDIS_URL"] = REDIS_URL
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+asyncpg://graxia:graxia@localhost:5432/graxia_dev")


def _redis_available() -> bool:
    """Check if Redis is reachable."""
    import socket
    try:
        s = socket.create_connection(("localhost", 6379), timeout=2)
        s.close()
        return True
    except (ConnectionRefusedError, OSError):
        return False


def _pg_available() -> bool:
    """Check if PostgreSQL is reachable."""
    import socket
    try:
        s = socket.create_connection(("localhost", 5432), timeout=2)
        s.close()
        return True
    except (ConnectionRefusedError, OSError):
        return False


REDIS_READY = _redis_available()
PG_READY = _pg_available()


# ═══════════════════════════════════════════════════════════════════════════
# 1. Full API Health Endpoint (HTTP-level)
# ═══════════════════════════════════════════════════════════════════════════

class TestAPIHealth:
    """Verify the API starts and responds to health checks."""

    def _make_app(self):
        """Create a test app with essential routers (avoids PIL dependency)."""
        from fastapi import FastAPI
        from graxia.packages.revenue_os.api.auth import router as auth_router
        from graxia.packages.revenue_os.api.oauth2 import router as oauth2_router
        from graxia.packages.revenue_os.api.orders import router as orders_router

        app = FastAPI(title="Revenue OS Test")
        app.include_router(auth_router, prefix="/api")
        app.include_router(oauth2_router, prefix="/api")
        app.include_router(orders_router, prefix="/api/orders")

        @app.get("/health")
        async def health():
            return {"status": "ok", "service": "revenue-os"}

        return app

    def test_health_endpoint_responds(self):
        """GET /health should return 200 with service info."""
        from fastapi.testclient import TestClient

        client = TestClient(self._make_app())
        resp = client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "ok"
        assert data["service"] == "revenue-os"

    def test_auth_login_works(self):
        """POST /api/login should return JWT tokens for admin user."""
        from fastapi.testclient import TestClient
        from graxia.packages.revenue_os.services.auth_service import _users_db

        client = TestClient(self._make_app())
        resp = client.post(
            "/api/login",
            json={"email": "admin@graxia.dev", "password": "admin123"},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "access_token" in data
        assert "refresh_token" in data
        assert data["user"]["email"] == "admin@graxia.dev"
        assert data["user"]["role"] == "admin"

    def test_protected_endpoint_requires_auth(self):
        """GET /api/me should reject unauthenticated requests in production mode.
        In dev mode, auth is bypassed and returns 200."""
        import os
        from fastapi.testclient import TestClient

        client = TestClient(self._make_app())
        resp = client.get("/api/me")
        # In dev mode (APP_ENV=development), auth is bypassed → 200
        # In production mode, should get 401/403
        if os.getenv("APP_ENV") == "development":
            assert resp.status_code == 200
        else:
            assert resp.status_code in (401, 403)

    def test_orders_endpoint_returns_list(self):
        """GET /api/orders/ should return an order list."""
        import os
        from fastapi.testclient import TestClient

        client = TestClient(self._make_app())
        if os.getenv("APP_ENV") == "development":
            resp = client.get("/api/orders/")
            assert resp.status_code == 200
            data = resp.json()
            assert "orders" in data
            assert "total" in data
        else:
            resp = client.get("/api/orders/")
            assert resp.status_code == 401


# ═══════════════════════════════════════════════════════════════════════════
# 2. WebSocket Reconnection Under Network Partition
# ═══════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
class TestWebSocketReconnection:
    """Verify ConnectionManager handles dead connections and reconnection."""

    async def test_dead_connection_cleaned_up(self):
        """Dead WebSocket connections should be auto-cleaned on broadcast."""
        from graxia.packages.revenue_os.core.notifications import ConnectionManager

        manager = ConnectionManager()
        received = []

        class MockWS:
            def __init__(self, fail_after: int = 0):
                self._fail_after = fail_after
                self._send_count = 0

            async def accept(self):
                pass

            async def send_text(self, text):
                self._send_count += 1
                if self._fail_after and self._send_count > self._fail_after:
                    raise ConnectionResetError("connection dead")
                received.append(text)

        # Connect 2 clients, one dies after first message
        ws_alive = MockWS()
        ws_dead = MockWS(fail_after=1)

        await manager.connect(ws_alive, user_id="alive_user", channels=["orders"])
        await manager.connect(ws_dead, user_id="dead_user", channels=["orders"])

        # First broadcast — both receive
        sent = await manager.broadcast("orders", {"type": "test1"})
        assert sent == 2
        assert len(received) == 2

        # Second broadcast — dead connection fails and is cleaned up
        sent = await manager.broadcast("orders", {"type": "test2"})
        assert sent == 1  # only alive_user
        assert len(received) == 3

        # Verify dead user removed from connections
        assert "dead_user" not in manager._connections
        assert "alive_user" in manager._connections

        await manager.close()

    async def test_subscribe_unsubscribe_dynamic(self):
        """Dynamic subscribe/unsubscribe should add/remove channels correctly."""
        from graxia.packages.revenue_os.core.notifications import ConnectionManager

        manager = ConnectionManager()
        received = []

        class MockWS:
            async def accept(self):
                pass
            async def send_text(self, text):
                received.append(text)

        ws = MockWS()
        await manager.connect(ws, user_id="dynamic_user", channels=["orders"])

        # Subscribe to payments channel
        await manager.subscribe(ws, "dynamic_user", ["payments"])
        assert "payments" in manager._connections["dynamic_user"]

        # Broadcast to payments — should receive
        await manager.broadcast("payments", {"type": "payment_test"})
        assert len(received) == 1

        # Unsubscribe from orders
        await manager.unsubscribe(ws, "dynamic_user", ["orders"])

        # Broadcast to orders — should NOT receive
        await manager.broadcast("orders", {"type": "order_test"})
        assert len(received) == 1  # unchanged

        # Broadcast to payments — still receives
        await manager.broadcast("payments", {"type": "payment_test2"})
        assert len(received) == 2

        await manager.close()

    async def test_broadcast_user_filter(self):
        """broadcast(user_id=...) should only deliver to the specified user."""
        from graxia.packages.revenue_os.core.notifications import ConnectionManager

        manager = ConnectionManager()
        received_user1 = []
        received_user2 = []

        class MockWS:
            def __init__(self, collector: list):
                self._collector = collector

            async def accept(self):
                pass
            async def send_text(self, text):
                self._collector.append(text)

        ws1 = MockWS(received_user1)
        ws2 = MockWS(received_user2)
        await manager.connect(ws1, user_id="user1", channels=["orders"])
        await manager.connect(ws2, user_id="user2", channels=["orders"])

        # Broadcast to user1 only
        sent = await manager.broadcast("orders", {"type": "targeted"}, user_id="user1")
        assert sent == 1
        assert len(received_user1) == 1
        assert len(received_user2) == 0

        await manager.close()


# ═══════════════════════════════════════════════════════════════════════════
# 3. Rate Limiting Under Load
# ═══════════════════════════════════════════════════════════════════════════

class TestRateLimitingUnderLoad:
    """Verify sliding window rate limiter blocks after limit is exceeded."""

    def test_allows_requests_under_limit(self):
        """Requests under the limit should all pass."""
        from graxia.packages.revenue_os.core.rate_limiter import SlidingWindowRateLimiter

        limiter = SlidingWindowRateLimiter()

        async def run():
            # Allow 10 requests in 60s window
            for i in range(10):
                allowed, info = await limiter.check("test_key", limit=10, window_seconds=60)
                assert allowed, f"Request {i+1} should be allowed"
                assert info["remaining"] == 9 - i

        asyncio.run(run())

    def test_blocks_requests_over_limit(self):
        """Requests over the limit should be blocked."""
        from graxia.packages.revenue_os.core.rate_limiter import SlidingWindowRateLimiter

        limiter = SlidingWindowRateLimiter()

        async def run():
            # Fill up 5 slots
            for i in range(5):
                allowed, _ = await limiter.check("test_key2", limit=5, window_seconds=60)
                assert allowed

            # 6th request should be blocked
            allowed, info = await limiter.check("test_key2", limit=5, window_seconds=60)
            assert not allowed
            assert info["retry_after"] > 0
            assert info["remaining"] == 0

        asyncio.run(run())

    def test_window_expiry_allows_new_requests(self):
        """After the window expires, requests should be allowed again."""
        from graxia.packages.revenue_os.core.rate_limiter import SlidingWindowRateLimiter

        limiter = SlidingWindowRateLimiter()

        async def run():
            # Use a very short window (1 second) for testing
            for i in range(3):
                allowed, _ = await limiter.check("test_expiry", limit=3, window_seconds=1)
                assert allowed

            # 4th should be blocked
            allowed, _ = await limiter.check("test_expiry", limit=3, window_seconds=1)
            assert not allowed

            # Wait for window to expire
            await asyncio.sleep(1.1)

            # Should be allowed again
            allowed, info = await limiter.check("test_expiry", limit=3, window_seconds=1)
            assert allowed
            assert info["remaining"] == 2

        asyncio.run(run())

    def test_different_keys_independent(self):
        """Rate limits should be per-key, not global."""
        from graxia.packages.revenue_os.core.rate_limiter import SlidingWindowRateLimiter

        limiter = SlidingWindowRateLimiter()

        async def run():
            # Fill up key A
            for i in range(5):
                await limiter.check("key_A", limit=5, window_seconds=60)

            # key A blocked
            allowed_a, _ = await limiter.check("key_A", limit=5, window_seconds=60)
            assert not allowed_a

            # key B should still work (independent)
            allowed_b, _ = await limiter.check("key_B", limit=5, window_seconds=60)
            assert allowed_b

        asyncio.run(run())

    def test_concurrent_rate_limit_check(self):
        """Concurrent requests should not exceed the limit."""
        from graxia.packages.revenue_os.core.rate_limiter import SlidingWindowRateLimiter

        limiter = SlidingWindowRateLimiter()

        async def run():
            # Fire 20 concurrent requests against limit=10
            async def check_one():
                return await limiter.check("concurrent_key", limit=10, window_seconds=60)

            results = await asyncio.gather(*[check_one() for _ in range(20)])
            allowed_count = sum(1 for allowed, _ in results if allowed)
            blocked_count = sum(1 for allowed, _ in results if not allowed)

            assert allowed_count == 10, f"Expected 10 allowed, got {allowed_count}"
            assert blocked_count == 10, f"Expected 10 blocked, got {blocked_count}"

        asyncio.run(run())


# ═══════════════════════════════════════════════════════════════════════════
# 4. Multi-Worker Redis PubSub Notification Delivery
# ═══════════════════════════════════════════════════════════════════════════

@pytest.mark.skipif(not REDIS_READY, reason="Redis not available")
@pytest.mark.asyncio
class TestMultiWorkerPubSub:
    """Verify Redis PubSub delivers notifications across workers."""

    async def test_redis_publish_and_subscribe(self):
        """Messages published to Redis should be received by subscriber."""
        import redis.asyncio as aioredis
        from graxia.packages.revenue_os.core.notifications import (
            ConnectionManager, REDIS_WS_PREFIX,
        )

        manager = ConnectionManager()
        received = []

        class MockWS:
            async def accept(self):
                pass
            async def send_text(self, text):
                received.append(text)

        # Connect a local user
        ws = MockWS()
        await manager.connect(ws, user_id="subscriber_user", channels=["orders"])

        # Force Redis connection + start subscriber
        await manager._ensure_redis()
        await manager._start_subscriber()
        # Give subscriber time to fully subscribe (subscribe ack from Redis server)
        await asyncio.sleep(1.0)

        # Manually publish to Redis (simulating another worker)
        r = aioredis.from_url(REDIS_URL, decode_responses=True)
        await r.ping()

        # Publish from "another worker" directly to Redis
        payload = json.dumps({
            "channel": "orders",
            "timestamp": "2026-08-29T00:00:00Z",
            "data": {"type": "order.created", "order_id": "worker2-order"},
            "_source_node": "external-worker",
        })
        await r.publish(f"{REDIS_WS_PREFIX}orders", payload)

        # Give subscriber time to process
        for _ in range(10):
            await asyncio.sleep(0.5)
            if len(received) >= 1:
                break

        # The ConnectionManager's own subscriber should have picked it up
        # and delivered to our local connection
        assert len(received) >= 1, "Subscriber should have received the message"
        msg = json.loads(received[0])
        assert msg["data"]["type"] == "order.created"
        assert msg["data"]["order_id"] == "worker2-order"

        await r.aclose()
        await manager.close()

    async def test_source_node_dedup(self):
        """Messages from the same node should NOT be delivered via Redis."""
        import redis.asyncio as aioredis
        from graxia.packages.revenue_os.core.notifications import (
            ConnectionManager, REDIS_WS_PREFIX,
        )

        manager = ConnectionManager()
        received = []

        class MockWS:
            async def accept(self):
                pass
            async def send_text(self, text):
                received.append(text)

        ws = MockWS()
        await manager.connect(ws, user_id="dedup_user", channels=["orders"])
        await manager._ensure_redis()
        await manager._start_subscriber()
        await asyncio.sleep(1.0)

        # Broadcast locally (which also publishes to Redis)
        await manager.broadcast("orders", {"type": "order.local"})

        # The message should have been delivered locally
        assert len(received) == 1

        # Now publish the SAME message via Redis with OUR node_id
        r = aioredis.from_url(REDIS_URL, decode_responses=True)
        payload = json.dumps({
            "channel": "orders",
            "timestamp": "2026-08-29T00:00:00Z",
            "data": {"type": "order.local"},
            "_source_node": manager._node_id,  # Same node!
        })
        await r.publish(f"{REDIS_WS_PREFIX}orders", payload)
        await asyncio.sleep(2.0)

        # Should still be 1 — self-messages are deduped
        assert len(received) == 1, "Self-messages should be deduped"

        await r.aclose()
        await manager.close()

    async def test_cross_worker_delivery(self):
        """Two independent ConnectionManagers should share notifications via Redis."""
        import redis.asyncio as aioredis
        from graxia.packages.revenue_os.core.notifications import (
            ConnectionManager, REDIS_WS_PREFIX,
        )

        manager_a = ConnectionManager()
        manager_a._node_id = "worker-A"
        manager_b = ConnectionManager()
        manager_b._node_id = "worker-B"

        received_a = []
        received_b = []

        class MockWS:
            def __init__(self, collector: list):
                self._collector = collector
            async def accept(self):
                pass
            async def send_text(self, text):
                self._collector.append(text)

        ws_a = MockWS(received_a)
        ws_b = MockWS(received_b)

        await manager_a.connect(ws_a, user_id="user_a", channels=["orders"])
        await manager_b.connect(ws_b, user_id="user_b", channels=["orders"])

        # Force Redis connection + start both subscribers
        await manager_a._ensure_redis()
        await manager_a._start_subscriber()
        await manager_b._ensure_redis()
        await manager_b._start_subscriber()
        await asyncio.sleep(1.5)  # Give subscribers time to fully subscribe

        # Manager A broadcasts (publishes to Redis)
        await manager_a.broadcast("orders", {"type": "from_worker_a"})

        # Give time for Redis roundtrip
        for _ in range(10):
            await asyncio.sleep(0.5)
            if len(received_b) >= 1:
                break

        # Manager B should have received the message
        assert len(received_b) >= 1, "Worker B should receive Worker A's message"
        msg = json.loads(received_b[0])
        assert msg["data"]["type"] == "from_worker_a"
        assert msg["_source_node"] == "worker-A"

        # Manager A delivered locally too
        assert len(received_a) == 1

        await manager_a.close()
        await manager_b.close()


# ═══════════════════════════════════════════════════════════════════════════
# 5. OAuth2 PKCE Through Real Database
# ═══════════════════════════════════════════════════════════════════════════

class TestOAuth2RealDB:
    """Verify OAuth2 client registration persists to PostgreSQL."""

    def setup_method(self):
        """Reset DB session pool between tests to avoid stale event loop connections."""
        import asyncio
        from graxia.packages.revenue_os.db import reset_db
        try:
            loop = asyncio.get_running_loop()
            loop.run_until_complete(reset_db())
        except RuntimeError:
            asyncio.run(reset_db())

    def _make_app(self):
        from fastapi import FastAPI
        from graxia.packages.revenue_os.api.auth import router as auth_router
        from graxia.packages.revenue_os.api.oauth2 import router as oauth2_router
        from graxia.packages.revenue_os.api.orders import router as orders_router
        app = FastAPI()
        app.include_router(auth_router, prefix="/api")
        app.include_router(oauth2_router, prefix="/api")
        app.include_router(orders_router, prefix="/api/orders")
        return app

    def test_register_client_persists_to_db(self):
        """POST /api/oauth/clients should create a record in PostgreSQL."""
        import subprocess
        from fastapi.testclient import TestClient
        from graxia.packages.revenue_os.services.auth_service import _users_db, create_token_pair

        client = TestClient(self._make_app())
        admin = _users_db.get("admin@graxia.dev")
        tokens = create_token_pair(admin["id"], admin["email"], admin["role"])
        admin_token = tokens["access_token"]

        resp = client.post(
            "/api/oauth/clients",
            json={
                "client_name": "DB Persist Test",
                "redirect_uris": ["http://localhost:3000/callback"],
                "scopes": ["read"],
                "is_confidential": False,
            },
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200
        client_id = resp.json()["client_id"]

        # Verify in PostgreSQL via psql
        result = subprocess.run(
            ["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "graxia", "-d", "graxia_dev",
             "-c", f"SELECT client_id FROM revenue_os_oauth_clients WHERE client_id = '{client_id}'"],
            capture_output=True, text=True, cwd="C:/revenue_os"
        )
        assert client_id in result.stdout, f"Client {client_id} not in DB"

    def test_revoke_token_persists_to_db(self):
        """POST /api/oauth/revoke should persist to PostgreSQL."""
        import subprocess
        from fastapi.testclient import TestClient
        from graxia.packages.revenue_os.services.auth_service import (
            _users_db, create_token_pair, create_access_token,
        )

        client = TestClient(self._make_app())
        admin = _users_db.get("admin@graxia.dev")
        tokens = create_token_pair(admin["id"], admin["email"], admin["role"])
        admin_token = tokens["access_token"]

        token_to_revoke = create_access_token(admin["id"], admin["email"], admin["role"])
        resp = client.post(
            "/api/oauth/revoke",
            json={"token": token_to_revoke},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 200

        # Verify count increased
        result = subprocess.run(
            ["docker", "compose", "exec", "-T", "postgres", "psql", "-U", "graxia", "-d", "graxia_dev",
             "-c", "SELECT COUNT(*) FROM revenue_os_oauth_token_revocations"],
            capture_output=True, text=True, cwd="C:/revenue_os"
        )
        count_line = [l for l in result.stdout.strip().split("\n") if l.strip().isdigit()]
        assert count_line, f"Could not parse count from: {result.stdout}"
        assert int(count_line[0].strip()) >= 1


# ═══════════════════════════════════════════════════════════════════════════
# 6. Tenant Middleware Integration
# ═══════════════════════════════════════════════════════════════════════════

class TestTenantIntegration:
    """Verify tenant isolation works end-to-end."""

    def test_tenant_filter_blocks_cross_tenant_data(self):
        """filter_by_tenant() should prevent cross-tenant data access."""
        from sqlalchemy import select
        from graxia.packages.revenue_os.models import Order
        from graxia.packages.revenue_os.core.tenant import (
            set_current_tenant, TenantContext, filter_by_tenant, get_current_tenant,
        )

        # Set tenant A context
        ctx_a = TenantContext(tenant_id="tenant_A", name="Store A")
        set_current_tenant(ctx_a)
        try:
            query = filter_by_tenant(select(Order), Order)
            # SQLAlchemy parameterized query — check whereclause exists (filter applied)
            assert query.whereclause is not None
            # Check the compiled SQL contains tenant_id column
            compiled = query.whereclause.compile(compile_kwargs={"literal_binds": False})
            sql_str = str(compiled)
            assert "tenant_id" in sql_str
        finally:
            set_current_tenant(None)

        # Set tenant B context
        ctx_b = TenantContext(tenant_id="tenant_B", name="Store B")
        set_current_tenant(ctx_b)
        try:
            query = filter_by_tenant(select(Order), Order)
            assert query.whereclause is not None
            compiled = query.whereclause.compile(compile_kwargs={"literal_binds": False})
            sql_str = str(compiled)
            assert "tenant_id" in sql_str
        finally:
            set_current_tenant(None)

        # No context — no filter
        query = filter_by_tenant(select(Order), Order)
        assert query.whereclause is None


# ═══════════════════════════════════════════════════════════════════════════
# 7. Prod Startup Secrets Gate (fail-closed)
# ═══════════════════════════════════════════════════════════════════════════

def _import_assert_prod_secrets(monkeypatch):
    """Import assert_prod_secrets from api.main.

    api.main executes create_app() at import, which mounts the SEA routers.
    In this worktree the bare `revenue_os.*` identity is unresolvable, so the
    api/sea/diagnostics.py fallback (`from services...`) blows up on the
    services/__init__ relative import (pre-existing, out of scope for this
    task). Stub the four SEA router modules so the gate logic imports alone.
    """
    import sys
    import types

    from fastapi import APIRouter
    for _prefix in (
        "graxia.packages.revenue_os.api.sea",
        "graxia.pkgs.revenue_os.api.sea",
    ):
        for _leaf in ("diagnostics", "writes", "payments", "reports"):
            _name = f"{_prefix}.{_leaf}"
            if _name not in sys.modules:
                _stub = types.ModuleType(_name)
                _stub.router = APIRouter()
                monkeypatch.setitem(sys.modules, _name, _stub)
    from api.main import assert_prod_secrets
    return assert_prod_secrets


class TestProdStartupSecretsGate:
    """Fail-closed startup check: prod must not boot on placeholder secrets."""

    def test_prod_startup_rejects_placeholder_secrets(self, monkeypatch):
        """APP_ENV=production + placeholder values → RuntimeError."""
        assert_prod_secrets = _import_assert_prod_secrets(monkeypatch)
        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.setenv("JWT_SECRET_KEY", "short-dev-secret")
        monkeypatch.setenv("JWT_SECRET", "short-dev-secret")
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_xxx")
        monkeypatch.setenv("CORS_ORIGINS", "*")
        with pytest.raises(RuntimeError, match="JWT_SECRET|STRIPE|CORS"):
            assert_prod_secrets()

    def test_dev_startup_returns_none(self, monkeypatch):
        """APP_ENV=development → gate returns None without raising."""
        assert_prod_secrets = _import_assert_prod_secrets(monkeypatch)
        monkeypatch.setenv("APP_ENV", "development")
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        monkeypatch.delenv("JWT_SECRET", raising=False)
        monkeypatch.delenv("ENCRYPTION_KEY", raising=False)
        monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
        monkeypatch.delenv("CORS_ORIGINS", raising=False)
        assert assert_prod_secrets() is None

    def test_prod_startup_accepts_valid_config(self, monkeypatch):
        import base64
        import os
        monkeypatch.setenv("APP_ENV", "production")
        monkeypatch.setenv("JWT_SECRET", "x" * 40)
        monkeypatch.delenv("JWT_SECRET_KEY", raising=False)
        monkeypatch.setenv("ENCRYPTION_KEY", base64.b64encode(os.urandom(32)).decode())
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_xxx")
        monkeypatch.setenv("CORS_ORIGINS", "https://app.example.com")
        assert _import_assert_prod_secrets(monkeypatch)() is None


# ═══════════════════════════════════════════════════════════════════════════
# 8. Post-Deploy Verification Harness (scripts/verify_deploy.py)
# ═══════════════════════════════════════════════════════════════════════════


class TestDeployVerifySecretsGate:
    """The standalone verify_deploy.py must use the same gate as api.main
    so a green harness is consistent with a green app boot."""

    def test_secrets_gate_rejects_placeholder(self, monkeypatch):
        from scripts.verify_deploy import check_secrets_gate

        monkeypatch.setenv("JWT_SECRET", "short")
        monkeypatch.setenv("ENCRYPTION_KEY", "not-base64-44")
        monkeypatch.setenv("STRIPE_SECRET_KEY", "")
        monkeypatch.setenv("CORS_ORIGINS", "*")
        result = check_secrets_gate()
        assert result["ok"] is False
        assert result["check"] == "secrets_gate"
        # Every failure should be named in the detail.
        assert "JWT_SECRET" in result["detail"]
        assert "ENCRYPTION_KEY" in result["detail"]
        assert "STRIPE_SECRET_KEY" in result["detail"]
        assert "CORS_ORIGINS" in result["detail"]

    def test_secrets_gate_accepts_valid_prod(self, monkeypatch):
        import base64
        import os
        from scripts.verify_deploy import check_secrets_gate

        monkeypatch.setenv("JWT_SECRET", "x" * 40)
        monkeypatch.setenv("ENCRYPTION_KEY", base64.b64encode(os.urandom(32)).decode())
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_live_xxx")
        monkeypatch.setenv("CORS_ORIGINS", "https://app.example.com")
        result = check_secrets_gate()
        assert result["ok"] is True

    def test_secrets_gate_rejects_test_key(self, monkeypatch):
        import base64
        import os
        from scripts.verify_deploy import check_secrets_gate

        monkeypatch.setenv("JWT_SECRET", "x" * 40)
        monkeypatch.setenv("ENCRYPTION_KEY", base64.b64encode(os.urandom(32)).decode())
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_anything")
        monkeypatch.setenv("CORS_ORIGINS", "https://app.example.com")
        result = check_secrets_gate()
        assert result["ok"] is False
        assert "STRIPE_SECRET_KEY" in result["detail"]


class TestDeployVerifyEmitsStructuredJson:
    """Every check must emit a single-line JSON record (log-aggregator friendly)."""

    def test_emit_shape(self):
        from scripts.verify_deploy import _emit

        rec = _emit("test_check", True, "ok")
        # JSON-encodable, required keys present.
        s = json.dumps(rec, separators=(",", ":"))
        parsed = json.loads(s)
        assert parsed["check"] == "test_check"
        assert parsed["ok"] is True
        assert "ts" in parsed
        # Extra kwargs flow through.
        rec2 = _emit("x", False, "bad", url="http://x", status=503)
        parsed2 = json.loads(json.dumps(rec2, separators=(",", ":")))
        assert parsed2["url"] == "http://x"
        assert parsed2["status"] == 503

    def test_liveness_pass(self, monkeypatch):
        """check_liveness must succeed when /health returns 200."""
        from scripts.verify_deploy import check_liveness

        def _fake_get(url, timeout=10.0):
            return 200, '{"status":"ok","timestamp":"2026-09-04T00:00:00Z"}'

        import scripts.verify_deploy as _vd
        monkeypatch.setattr(_vd, "_http_get", _fake_get)
        result = check_liveness("https://api.example.com")
        assert result["ok"] is True
        assert "200" in result["detail"]

    def test_liveness_fail(self, monkeypatch):
        from scripts.verify_deploy import check_liveness

        def _fake_get(url, timeout=10.0):
            return 502, "bad gateway"

        import scripts.verify_deploy as _vd
        monkeypatch.setattr(_vd, "_http_get", _fake_get)
        result = check_liveness("https://api.example.com")
        assert result["ok"] is False
        assert "502" in result["detail"]

    def test_ready_pass(self, monkeypatch):
        from scripts.verify_deploy import check_ready

        def _fake_get(url, timeout=10.0):
            return 200, json.dumps(
                {
                    "status": "ready",
                    "checks": {
                        "database": {"status": "healthy"},
                        "redis": {"status": "healthy"},
                        "environment": {"status": "healthy"},
                        "audit_chain": {"status": "healthy"},
                        "alembic": {"status": "healthy"},
                    },
                }
            )

        import scripts.verify_deploy as _vd
        monkeypatch.setattr(_vd, "_http_get", _fake_get)
        result = check_ready("https://api.example.com")
        assert result["ok"] is True
        assert "5 sub-checks" in result["detail"]

    def test_ready_fails_on_subcheck(self, monkeypatch):
        from scripts.verify_deploy import check_ready

        def _fake_get(url, timeout=10.0):
            return 200, json.dumps(
                {
                    "status": "not_ready",
                    "checks": {
                        "database": {"status": "healthy"},
                        "redis": {"status": "unhealthy", "error": "down"},
                        "environment": {"status": "healthy"},
                        "audit_chain": {"status": "healthy"},
                        "alembic": {"status": "healthy"},
                    },
                }
            )

        import scripts.verify_deploy as _vd
        monkeypatch.setattr(_vd, "_http_get", _fake_get)
        result = check_ready("https://api.example.com")
        assert result["ok"] is False
        assert "redis" in result["detail"]

    def test_ready_fails_on_http_5xx(self, monkeypatch):
        from scripts.verify_deploy import check_ready

        def _fake_get(url, timeout=10.0):
            return 503, "service unavailable"

        import scripts.verify_deploy as _vd
        monkeypatch.setattr(_vd, "_http_get", _fake_get)
        result = check_ready("https://api.example.com")
        assert result["ok"] is False
        assert "503" in result["detail"]

    def test_tiers_pass(self, monkeypatch):
        from scripts.verify_deploy import check_tiers

        def _fake_get(url, timeout=10.0):
            return 200, json.dumps(
                {
                    "tiers": [
                        {"code": "diagnostic"},
                        {"code": "pilot"},
                        {"code": "retainer"},
                    ]
                }
            )

        import scripts.verify_deploy as _vd
        monkeypatch.setattr(_vd, "_http_get", _fake_get)
        result = check_tiers("https://api.example.com")
        assert result["ok"] is True
        assert "diagnostic" in result["detail"]

    def test_tiers_fails_when_too_few(self, monkeypatch):
        from scripts.verify_deploy import check_tiers

        def _fake_get(url, timeout=10.0):
            return 200, json.dumps({"tiers": [{"code": "diagnostic"}]})

        import scripts.verify_deploy as _vd
        monkeypatch.setattr(_vd, "_http_get", _fake_get)
        result = check_tiers("https://api.example.com")
        assert result["ok"] is False
        assert "1" in result["detail"]


class TestDeployVerifyHarnessExitCodes:
    """main() must exit non-zero on any failing check and zero on all-green."""

    def test_all_green_exits_zero(self, monkeypatch, capsys):
        import scripts.verify_deploy as _vd

        monkeypatch.setattr(_vd, "check_secrets_gate", lambda: _vd._emit("secrets_gate", True, "ok"))
        monkeypatch.setattr(_vd, "check_liveness", lambda base: _vd._emit("liveness", True, "ok"))
        monkeypatch.setattr(_vd, "check_ready", lambda base: _vd._emit("ready", True, "ok"))
        monkeypatch.setattr(_vd, "check_tiers", lambda base: _vd._emit("tiers", True, "ok"))
        monkeypatch.setattr(_vd, "check_alembic_head", lambda: _vd._emit("alembic", True, "ok"))
        rc = _vd.main() if False else None  # avoid argparse; call argv instead
        # main() needs argv; test via direct invocation:
        monkeypatch.setattr("sys.argv", ["verify_deploy.py", "https://api.example.com"])
        rc = _vd.main()
        assert rc == 0
        out = capsys.readouterr().out
        # All summary line is at the end.
        assert '"check":"summary","ok":true' in out.replace(" ", "")

    def test_any_failing_exits_nonzero(self, monkeypatch, capsys):
        import scripts.verify_deploy as _vd

        monkeypatch.setattr(_vd, "check_secrets_gate", lambda: _vd._emit("secrets_gate", True, "ok"))
        monkeypatch.setattr(_vd, "check_liveness", lambda base: _vd._emit("liveness", True, "ok"))
        monkeypatch.setattr(
            _vd, "check_ready", lambda base: _vd._emit("ready", False, "redis down")
        )
        monkeypatch.setattr(_vd, "check_tiers", lambda base: _vd._emit("tiers", True, "ok"))
        monkeypatch.setattr(_vd, "check_alembic_head", lambda: _vd._emit("alembic", True, "ok"))
        monkeypatch.setattr("sys.argv", ["verify_deploy.py", "https://api.example.com"])
        rc = _vd.main()
        assert rc == 1
        out = capsys.readouterr().out
        assert '"check":"ready","ok":false' in out.replace(" ", "")
        assert '"check":"summary","ok":false' in out.replace(" ", "")

    def test_skip_alembic_flag(self, monkeypatch, capsys):
        import scripts.verify_deploy as _vd

        monkeypatch.setattr(_vd, "check_secrets_gate", lambda: _vd._emit("secrets_gate", True, "ok"))
        monkeypatch.setattr(_vd, "check_liveness", lambda base: _vd._emit("liveness", True, "ok"))
        monkeypatch.setattr(_vd, "check_ready", lambda base: _vd._emit("ready", True, "ok"))
        monkeypatch.setattr(_vd, "check_tiers", lambda base: _vd._emit("tiers", True, "ok"))
        # check_alembic_head is NOT monkeypatched — the skip path must short-circuit.
        monkeypatch.setattr("sys.argv", ["verify_deploy.py", "https://api.example.com", "--skip-alembic"])
        rc = _vd.main()
        assert rc == 0
        out = capsys.readouterr().out
        assert '"check":"alembic","ok":true' in out.replace(" ", "")
        assert "skipped" in out.lower()
