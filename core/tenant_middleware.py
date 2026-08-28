"""
FastAPI Middleware for Multi-Tenant Isolation
=============================================
Extracts tenant_id from X-Tenant-ID header or JWT claims, sets TenantContext
via contextvars so that downstream services and query filters can access it.

Usage in api/main.py:
    from core.tenant_middleware import TenantMiddleware
    app.add_middleware(TenantMiddleware)
"""
from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from ..core.tenant import set_current_tenant, TenantContext
from ..services.auth_service import decode_token


class TenantMiddleware(BaseHTTPMiddleware):
    """Middleware that extracts and sets tenant context per request."""

    async def dispatch(self, request: Request, call_next) -> Response:
        tenant_id = None
        tenant_name = ""
        plan = "free"

        # 1. Try X-Tenant-ID header first
        header_tenant = request.headers.get("x-tenant-id")
        if header_tenant:
            tenant_id = header_tenant
            tenant_name = f"Tenant {header_tenant}"

        # 2. Try JWT claims
        if not tenant_id:
            auth_header = request.headers.get("authorization", "")
            if auth_header.startswith("Bearer "):
                token = auth_header[7:]
                try:
                    payload = decode_token(token)
                    if payload and "tenant_id" in payload:
                        tenant_id = payload["tenant_id"]
                        tenant_name = payload.get("tenant_name", "")
                        plan = payload.get("plan", "free")
                except Exception:
                    pass

        # 3. Set tenant context
        if tenant_id:
            set_current_tenant(TenantContext(
                tenant_id=tenant_id,
                name=tenant_name,
                plan=plan,
            ))

        try:
            response = await call_next(request)
            return response
        finally:
            # Clear tenant context after request
            set_current_tenant(None)
