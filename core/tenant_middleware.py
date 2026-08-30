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

# Top-level imports intentionally omitted — re-imported in dispatch() for lazy loading


class TenantMiddleware(BaseHTTPMiddleware):
    """Middleware that extracts and sets tenant context per request.

    Spec L237-239: tenant ownership is resolved from the JWT `sub` claim
    through a server-side membership table. The `X-Tenant-Id` header is a
    *verification* header only — if present and different from the resolved
    tenant, the request is rejected with 403.

    Order:
      1. Decode Authorization Bearer → JWT.sub → resolve tenant via
         services.auth_service.get_tenant_for_user (server-side membership
         table). If absent, no tenant context.
      2. If X-Tenant-Id is present and differs from the resolved tenant_id,
         return 403. Same or absent is OK.
      3. Set TenantContext for downstream services.
    """

    async def dispatch(self, request: Request, call_next) -> Response:
        from ..services.auth_service import decode_token, get_tenant_for_user

        tenant_id = None
        tenant_name = ""
        plan = "free"

        # 1. Resolve tenant from JWT (spec L237-239: never trust X-Tenant-Id
        # as the source of truth; it is verification-only).
        auth_header = request.headers.get("authorization", "")
        if auth_header.startswith("Bearer "):
            token = auth_header[7:]
            try:
                payload = decode_token(token)
            except Exception:
                payload = None
            if payload and "sub" in payload:
                # server-side membership table; never trust JWT claims alone
                resolved = get_tenant_for_user(payload["sub"])
                if resolved is not None:
                    tenant_id, tenant_name, plan = resolved

        # 2. X-Tenant-Id is verification-only against JWT. If both exist
        #    and disagree, reject 403. The header is NEVER used as a
        #    fallback when no JWT is present (spec L237-239).
        header_tenant = request.headers.get("x-tenant-id")
        if header_tenant and tenant_id and header_tenant != tenant_id:
            from starlette.responses import JSONResponse
            return JSONResponse(
                {"detail": "tenant_spoof_attempt_rejected"},
                status_code=403,
            )

        # 3. Set tenant context ONLY when resolved from JWT. No fallback
        #    to header — spec L237-239: never trust X-Tenant-Id as the
        #    source of truth. A request with no JWT and a header gets
        #    tenant_id=None; downstream auth (get_current_user) returns 401.
        if tenant_id:
            from .tenant import set_current_tenant, TenantContext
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
            from .tenant import set_current_tenant
            set_current_tenant(None)
