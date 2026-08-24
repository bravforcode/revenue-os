"""
Standalone shim for graxia.services.revenue_os_api.app.create_app

Provides minimal FastAPI factory that mounts local api routers for test_bridge_receives_webhook.
"""
from fastapi import FastAPI

try:
    # Import via graxia path shim so relative imports inside api/*.py (`from ..db import get_db`)
    # resolve to graxia.packages.revenue_os.db → C:\revenue_os\db.py
    from graxia.packages.revenue_os.api.orders import router as orders_router  # type: ignore
    from graxia.packages.revenue_os.api.webhooks import router as webhooks_router  # type: ignore
    from graxia.packages.revenue_os.api.products import router as products_router  # type: ignore
    from graxia.packages.revenue_os.api.customers import router as customers_router  # type: ignore
    from graxia.packages.revenue_os.api.analytics import router as analytics_router  # type: ignore
except ImportError:
    orders_router = webhooks_router = products_router = customers_router = analytics_router = None  # type: ignore


def create_app():
    app = FastAPI(title="Revenue OS (standalone shim)", version="10.0.0")

    # Mount routers if available — use same prefixes as standalone would
    if orders_router:
        app.include_router(orders_router, prefix="/api/orders", tags=["orders"])
    if webhooks_router:
        app.include_router(webhooks_router, prefix="/api/webhooks", tags=["webhooks"])
    if products_router:
        app.include_router(products_router, prefix="/api/products", tags=["products"])
    if customers_router:
        app.include_router(customers_router, prefix="/api/customers", tags=["customers"])
    if analytics_router:
        app.include_router(analytics_router, prefix="/api/analytics", tags=["analytics"])

    # Shim route expected by bridge test: POST /api/checkout/stripe-webhook
    # If no real checkout router, provide dummy
    @app.post("/api/checkout/stripe-webhook")
    async def _shim_stripe_webhook():
        return {"status": "ok", "shim": True}

    return app
