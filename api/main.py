"""
Revenue OS API entrypoint (standalone).

Run from C:\revenue_os:
    uv run uvicorn api.main:app --reload

Routers are imported through the graxia path shim so their internal relative
imports (`from ..db import get_db`) resolve exactly like they do under pytest.
"""
import base64
import os

from dotenv import load_dotenv

load_dotenv()  # must run before any module reads DATABASE_URL / APP_ENV

from fastapi import FastAPI  # noqa: E402
from graxia.packages.revenue_os.api.analytics import router as analytics_router  # noqa: E402
from graxia.packages.revenue_os.api.apikeys import router as apikeys_router  # noqa: E402
from graxia.packages.revenue_os.api.approvals import router as approvals_router  # noqa: E402
from graxia.packages.revenue_os.api.audit_log import router as audit_router  # noqa: E402
from graxia.packages.revenue_os.api.auth import router as auth_router  # noqa: E402
from graxia.packages.revenue_os.api.auto_post.billing import (
    router as outreach_billing_router,  # noqa: E402
)
from graxia.packages.revenue_os.api.auto_post.router import router as outreach_router  # noqa: E402
from graxia.packages.revenue_os.api.campaigns import router as campaigns_router  # noqa: E402
from graxia.packages.revenue_os.api.customers import router as customers_router  # noqa: E402
from graxia.packages.revenue_os.api.dashboard import router as dashboard_router  # noqa: E402
from graxia.packages.revenue_os.api.dead_letter import router as dead_letter_router  # noqa: E402
from graxia.packages.revenue_os.api.health import router as health_router  # noqa: E402
from graxia.packages.revenue_os.api.line_oa import router as line_oa_router  # noqa: E402
from graxia.packages.revenue_os.api.oauth2 import router as oauth2_router  # noqa: E402
from graxia.packages.revenue_os.api.orders import router as orders_router  # noqa: E402
from graxia.packages.revenue_os.api.payout_csv import router as payout_csv_router  # noqa: E402
from graxia.packages.revenue_os.api.products import router as products_router  # noqa: E402
from graxia.packages.revenue_os.api.promptpay import router as promptpay_router  # noqa: E402
from graxia.packages.revenue_os.api.promptpay_callback import (
    router as promptpay_callback_router,  # noqa: E402
)
from graxia.packages.revenue_os.api.stripe_export import (
    router as stripe_export_router,  # noqa: E402
)
from graxia.packages.revenue_os.api.subscriptions import (
    router as subscriptions_router,  # noqa: E402
)
from graxia.packages.revenue_os.api.suppliers import router as suppliers_router  # noqa: E402
from graxia.packages.revenue_os.api.telegram import router as telegram_router  # noqa: E402
from graxia.packages.revenue_os.api.webhook_logs import router as webhook_logs_router  # noqa: E402
from graxia.packages.revenue_os.api.webhooks import router as webhooks_router  # noqa: E402
from graxia.packages.revenue_os.api.websocket import router as ws_router  # noqa: E402
from graxia.packages.revenue_os.api.websocket import stats_router as ws_stats_router

from graxia.services.revenue_os_api.routers.checkout import router as checkout_router  # noqa: E402


def assert_prod_secrets() -> None:
    """Fail-closed startup gate: refuse a production boot on placeholder secrets.

    No-op unless APP_ENV=production. In production raises RuntimeError
    listing every offending setting:
      - JWT_SECRET (canonical; the name the auth service reads),
        if shorter than 32 bytes;
      - ENCRYPTION_KEY (whitespace-stripped) not a 44-char base64 of 32 bytes;
      - STRIPE_SECRET_KEY missing or still a test key (sk_test_...);
      - CORS_ORIGINS containing a wildcard.
    """
    if os.getenv("APP_ENV") != "production":
        return None
    errs: list[str] = []
    jwt_secret = os.getenv("JWT_SECRET", "")
    if len(jwt_secret.encode("utf-8")) < 32:
        errs.append("JWT_SECRET must be 32+ bytes in production")
    ek = os.getenv("ENCRYPTION_KEY", "").strip()
    if len(ek) != 44:
        errs.append("ENCRYPTION_KEY must be 32-byte base64 (44 chars) in production")
    else:


        try:
            if len(base64.b64decode(ek, validate=True)) != 32:
                errs.append("ENCRYPTION_KEY must decode to 32 bytes in production")
        except Exception:
            errs.append("ENCRYPTION_KEY must be valid base64 in production")
    _stripe_secret = os.getenv("STRIPE_SECRET_KEY", "")
    if not _stripe_secret or _stripe_secret.startswith("sk_test_"):
        errs.append("STRIPE_SECRET_KEY is still a test key in production")
    if "*" in os.getenv("CORS_ORIGINS", ""):
        errs.append("CORS_ORIGINS must not contain * in production")
    if errs:
        raise RuntimeError("prod secrets invalid: " + "; ".join(errs))
    return None


def create_app() -> FastAPI:
    assert_prod_secrets()
    app = FastAPI(title="Revenue OS", version="11.0.0")

    # ── CORS (must be added first — Starlette processes middlewares in reverse order) ──
    from fastapi.middleware.cors import CORSMiddleware
    if os.getenv("APP_ENV") == "production":
        allow_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
    else:
        allow_origins = ["http://localhost:3000", "http://localhost:3001"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── Multi-tenant middleware (extracts X-Tenant-ID header) ───────────
    try:
        from ..core.tenant_middleware import TenantMiddleware
        app.add_middleware(TenantMiddleware)
    except Exception:
        pass  # optional — tenant middleware not required for single-tenant

    # ── Core CRUD ─────────────────────────────────────────────────────────
    # NOTE (real-data audit): the customers/campaigns/subscriptions/
    # suppliers/keys/audit/webhook-logs routers declare ABSOLUTE
    # prefixes internally (e.g. APIRouter(prefix="/api/customers")).
    # They MUST be mounted WITHOUT an extra prefix, otherwise every
    # route doubles up (e.g. /api/customers/api/customers) and the
    # dashboard's single-prefix calls 404. orders/products routers use
    # relative prefixes, so they keep their mount prefix.
    app.include_router(orders_router, prefix="/api/orders", tags=["orders"])
    app.include_router(products_router, prefix="/api/products", tags=["products"])
    app.include_router(customers_router, tags=["customers"])
    app.include_router(campaigns_router, tags=["campaigns"])
    app.include_router(subscriptions_router, tags=["subscriptions"])
    app.include_router(suppliers_router, tags=["suppliers"])
    app.include_router(outreach_router)
    app.include_router(outreach_billing_router)

    # ── Analytics & Dashboard ──────────────────────────────────────────────
    app.include_router(analytics_router, prefix="/api/analytics", tags=["analytics"])
    app.include_router(dashboard_router, prefix="/api", tags=["dashboard"])
    # Approvals list + approve/reject (router carries its own absolute
    # /api/approvals prefix — mount bare, same rule as customers/keys).
    app.include_router(approvals_router, tags=["approvals"])

    # ── Webhooks & Integrations ────────────────────────────────────────────
    # (webhook_logs router has an absolute internal prefix — mount bare.)
    app.include_router(webhooks_router, prefix="/api/webhooks", tags=["webhooks"])
    app.include_router(webhook_logs_router, tags=["webhook-logs"])
    app.include_router(checkout_router, prefix="/api/checkout", tags=["checkout"])
    app.include_router(line_oa_router, prefix="/api", tags=["line-oa"])
    app.include_router(telegram_router, prefix="/api", tags=["telegram"])

    # ── Payments & Payouts ─────────────────────────────────────────────────
    app.include_router(promptpay_router, prefix="/api", tags=["promptpay"])
    app.include_router(promptpay_callback_router, prefix="/api", tags=["promptpay-callback"])
    app.include_router(payout_csv_router, prefix="/api", tags=["payouts"])
    app.include_router(stripe_export_router, prefix="/api", tags=["payouts-export"])
    app.include_router(dead_letter_router, prefix="/api", tags=["dead-letter"])

    # ── Auth & Admin ───────────────────────────────────────────────────────
    # (audit router has an absolute internal prefix — mount bare; see note
    # above. apikeys router likewise.)
    app.include_router(auth_router, prefix="/api", tags=["auth"])
    app.include_router(audit_router, tags=["audit"])

    # ── API Keys & OAuth2 ──────────────────────────────────────────────────
    app.include_router(apikeys_router, tags=["api-keys"])
    app.include_router(oauth2_router, prefix="/api", tags=["oauth2"])
    app.include_router(ws_router, tags=["websocket"])
    app.include_router(ws_stats_router, prefix="/api", tags=["websocket"])

    # ── Health & Monitoring ────────────────────────────────────────────────
    app.include_router(health_router, tags=["health"])

    # Graxia SEA Proof-to-Profit (Phase 3+4)
    # Sub-routers use prefix="/diagnostics" and "/writes"; the /api/sea
    # mount below concatenates to /api/sea/diagnostics and /api/sea/writes.
    # NO try/except: a failed import = the SEA surface is unreachable;
    # silently skipping the mount would hide that. Let it fail loudly.
    from graxia.packages.revenue_os.api.sea.diagnostics import (
        router as sea_diagnostics_router,
    )
    from graxia.packages.revenue_os.api.sea.writes import (
        router as sea_writes_router,
    )
    app.include_router(
        sea_diagnostics_router, prefix="/api/sea", tags=["sea-diagnostics"]
    )
    app.include_router(
        sea_writes_router, prefix="/api/sea", tags=["sea-writes"]
    )

    # Phase 5 SEA Stripe webhook (separate mount; not under sea_diagnostics).
    from graxia.packages.revenue_os.api.sea.payments import (
        router as sea_payments_router,
    )
    app.include_router(
        sea_payments_router, prefix="/api/sea", tags=["sea-payments"]
    )

    # Phase 5 SEA report delivery (PDF/CSV/JSON).
    from graxia.packages.revenue_os.api.sea.reports import (
        router as sea_reports_router,
    )
    app.include_router(
        sea_reports_router, prefix="/api/sea", tags=["sea-reports"]
    )

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": "revenue-os"}

    _bootstrap_admin_user()

    return app


def _bootstrap_admin_user() -> None:
    """Create the first admin user from env at startup (if configured).

    Reads SEED_ADMIN_EMAIL + SEED_ADMIN_PASSWORD (+ optional
    SEED_ADMIN_NAME, default "Admin"). No-op when either var is unset.
    Idempotent: skips silently when the email already exists.

    Why at startup and not a seed script: the standalone user store is
    an in-memory dict (services/auth_service.py:_users_db), so a
    separate seed process cannot populate the RUNNING server's memory.
   Env-driven first-boot bootstrap (the createsuperuser --noinput
    pattern) is the standard answer. Remove both vars after the first
    login, or keep them — re-bootstrapping an existing email is a
    no-op, never a password reset.
    """
    import asyncio
    import logging

    logger = logging.getLogger("revenue_os.bootstrap")
    email = os.getenv("SEED_ADMIN_EMAIL", "").strip()
    password = os.getenv("SEED_ADMIN_PASSWORD", "")
    if not email or not password:
        return None

    async def _run() -> None:
        from graxia.packages.revenue_os.db import get_db_session
        from graxia.packages.revenue_os.services.auth_service import (
            UserCreate,
            _load_users_from_db,
            create_user,
        )

        async with get_db_session() as session:
            # Hydrate the in-memory cache from persisted rows FIRST so a
            # restart finds existing accounts (otherwise create_user
            # below would raise ValueError on the duplicate email and,
            # worse, a post-restart login would 401 until re-seeded).
            loaded = await _load_users_from_db(session)
            if loaded:
                logger.info("bootstrap hydrated %d user(s) from DB", loaded)
            try:
                user = await create_user(
                    session,
                    UserCreate(
                        email=email,
                        password=password,
                        name=os.getenv("SEED_ADMIN_NAME", "Admin"),
                        role="admin",
                    ),
                )
            except ValueError:
                logger.info("bootstrap admin %s already exists; skipping", email)
                return None
            await session.commit()
            logger.warning(
                "bootstrap admin %s created (id=%s); "
                "unset SEED_ADMIN_PASSWORD after first login",
                email, user["id"],
            )
            return None

    asyncio.run(_run())
    return None


app = create_app()
