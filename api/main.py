"""
Revenue OS API entrypoint (standalone).

Run from C:\revenue_os:
    uv run uvicorn api.main:app --reload

Routers are imported through the graxia path shim so their internal relative
imports (`from ..db import get_db`) resolve exactly like they do under pytest.
"""
from dotenv import load_dotenv

load_dotenv()  # must run before any module reads DATABASE_URL / APP_ENV

from fastapi import FastAPI  # noqa: E402

from graxia.packages.revenue_os.api.analytics import router as analytics_router  # noqa: E402
from graxia.packages.revenue_os.api.customers import router as customers_router  # noqa: E402
from graxia.packages.revenue_os.api.orders import router as orders_router  # noqa: E402
from graxia.packages.revenue_os.api.products import router as products_router  # noqa: E402
from graxia.packages.revenue_os.api.webhooks import router as webhooks_router  # noqa: E402
from graxia.services.revenue_os_api.routers.checkout import router as checkout_router  # noqa: E402
from graxia.packages.revenue_os.api.line_oa import router as line_oa_router  # noqa: E402
from graxia.packages.revenue_os.api.payout_csv import router as payout_csv_router  # noqa: E402
from graxia.packages.revenue_os.api.promptpay import router as promptpay_router  # noqa: E402
from graxia.packages.revenue_os.api.promptpay_callback import router as promptpay_callback_router  # noqa: E402
from graxia.packages.revenue_os.api.telegram import router as telegram_router  # noqa: E402
from graxia.packages.revenue_os.api.stripe_export import router as stripe_export_router  # noqa: E402
from graxia.packages.revenue_os.api.dashboard import router as dashboard_router  # noqa: E402
from graxia.packages.revenue_os.api.dead_letter import router as dead_letter_router  # noqa: E402


def create_app() -> FastAPI:
    app = FastAPI(title="Revenue OS", version="10.0.0")

    app.include_router(orders_router, prefix="/api/orders", tags=["orders"])
    app.include_router(products_router, prefix="/api/products", tags=["products"])
    app.include_router(webhooks_router, prefix="/api/webhooks", tags=["webhooks"])
    app.include_router(customers_router, prefix="/api/customers", tags=["customers"])
    app.include_router(analytics_router, prefix="/api/analytics", tags=["analytics"])
    app.include_router(checkout_router, prefix="/api/checkout", tags=["checkout"])
    app.include_router(line_oa_router, prefix="/api", tags=["line-oa"])
    app.include_router(payout_csv_router, prefix="/api", tags=["payouts"])
    app.include_router(promptpay_router, prefix="/api", tags=["promptpay"])
    app.include_router(promptpay_callback_router, prefix="/api", tags=["promptpay-callback"])
    app.include_router(telegram_router, prefix="/api", tags=["telegram"])
    app.include_router(stripe_export_router, prefix="/api", tags=["payouts-export"])
    app.include_router(dashboard_router, prefix="/api", tags=["dashboard"])
    app.include_router(dead_letter_router, prefix="/api", tags=["dead-letter"])

    @app.get("/health")
    async def health():
        return {"status": "ok", "service": "revenue-os"}

    return app


app = create_app()
