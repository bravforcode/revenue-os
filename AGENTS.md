# AGENTS.md — Revenue OS Standalone

> Standalone snapshot of `graxia/packages/revenue_os` at `C:\revenue_os` (not a git repo, no `opencode.json`). Origin: `C:\Users\menum\graxia os\graxia\packages\revenue_os` (345 files). Contains `README_STANDALONE.md` + `README_PHASE2.md` for provenance; no `pyproject.toml`, no `alembic` config, no `docker/compose`.

## Stack
- Python (FastAPI, SQLAlchemy 2 async+asyncpg, Celery+Redis, Anthropic Claude, Resend), PostgreSQL, Redis.
- Deps only in `requirements.txt` (no lockfile, no `pyproject.toml`). `start.ps1` uses `python -m venv venv` + `pip install -r requirements.txt`; equivalent with `uv` is `uv pip install -r requirements.txt` / `uv run <cmd>`.
- No ruff/biome/pytest.ini configured — don't assume lint/format/typecheck commands exist.

## Setup & Env
```powershell
cd C:\revenue_os
copy .env.example .env   # then fill DATABASE_URL, REDIS_URL, CELERY_*, RESEND_API_KEY, ANTHROPIC_API_KEY
# .env.example uses ENV=development; app code checks APP_ENV/ENV (dev fallback: postgresql+asyncpg://graxia:graxia@localhost:5432/graxia_dev)
uv pip install -r requirements.txt   # or: python -m venv venv; .\venv\Scripts\Activate.ps1; pip install -r requirements.txt
```
- No `alembic.ini` in this snapshot — `alembic upgrade head` from `README_STANDALONE.md` will fail until migrations are restored. DB schema lives in `models.py` via `Base.metadata.create_all` in tests.
- `db.py` has dual mode: tries `app.database.AsyncSessionLocal` from `../../backend`; falls back to `DATABASE_URL`/`DATABASE_POOL_SIZE`/`DATABASE_MAX_OVERFLOW` engine. `get_db_session()` / `get_db()` are `@asynccontextmanager` that auto-commit/rollback — always use `async with get_db_session() as db:` in Celery/tasks.

## Running
- Celery factory: `celery/celery_app.py:create_revenue_os_celery_app(settings)` — expects `CELERY_BROKER_URL`/`CELERY_RESULT_BACKEND`/`APP_ENV`. Module entrypoint for CLI is `celery/entrypoint.py:app`:
  ```powershell
  celery -A celery.celery_app worker --loglevel=info        # this snapshot
  celery -A celery.celery_app worker --beat --loglevel=info # beat+worker (start.ps1 suggestion)
  # original monorepo path (used in beat_schedule task names): celery -A graxia.packages.revenue_os.celery.entrypoint:app worker --loglevel=info
  ```
- No `api/main.py` or `app.py` in snapshot — API is routers only (`api/orders.py`, `api/products.py`, `api/webhooks.py`, `api/customers.py`, `api/analytics.py`). Don't try `uvicorn api.main:app`.

## Tests — Gotchas
- 59 tests in `tests/`; fixtures in `tests/conftest.py`. `TEST_DATABASE_URL` = `$DATABASE_URL` with last path segment replaced by `revenue_os_test` (default `postgresql+asyncpg://graxia:graxia@localhost:5432/revenue_os_test`). Requires live Postgres + Redis.
- `tests/conftest.py` `test_engine` creates/drops all tables via `Base.metadata`; `db_session` deletes rows in `reversed(Base.metadata.sorted_tables)` order per test then yields — don't wrap in outer transaction (services commit internally). Drop swallows `CircularDependencyError` from FK cycle `revenue_os_ai_drafts`↔`revenue_os_approvals` — intentional.
- **Standalone imports are broken** — `models.py:from graxia.database import Base`, `tests/conftest.py:from graxia.database import Base`, and ~10 other files import `from graxia.*` (`services`, `channels/supplier_pod.py`, `tests/test_*`). `uv run pytest` currently fails `ModuleNotFoundError: No module named 'graxia'`. Fix by adding monorepo to `PYTHONPATH`/`sys.path` or patching imports to a local `Base = declarative_base()` shim — don't edit 12 files blindly without confirming target layout.
- Beat task names in `celery_app.py` use `graxia.packages.revenue_os.celery.tasks.*` — wrong for standalone `celery -A celery.celery_app`; align `PYTHONPATH` or rename to `celery.tasks.*`.
- `task_always_eager = (APP_ENV == "test")` — Celery tasks run inline in tests.
- Mock fixtures: `mock_resend_client`, `mock_anthropic_client` in conftest. No external API calls in tests.
```powershell
uv run pytest tests/test_validators.py -v   # minimal import check (still needs graxia fix)
uv run pytest tests/ -v                     # full suite — needs Postgres+Redis running
uv run pytest tests/test_order_idempotency.py -v  # single-file example
```

## Architecture — Where to Edit
- `models.py` — single source for ~35 tables, all `__tablename__ = revenue_os_*` (Order, LedgerEntry, Entitlement, Subscription, Product, WebhookEvent, etc.). Imports `Base` from `graxia.database` — keep table args / constraints intact; idempotency via `(platform, platform_order_id)` unique constraint.
- `enums.py` / `constants.py` — source of truth for `StrEnum`s (OrderStatus, DeliveryStatus, ChannelType, etc.) and `HR_01–HR_26` hard rules + thresholds (`CAMPAIGN_BUDGET_WARNING 0.8`, `CRITICAL 0.95`, `WEBHOOK_TIMEOUT 30s`, `INCIDENT_AUTO_RESOLVE 30d`). Respect `HR_04` (ledger append-only), `HR_03` (orders require idempotency keys), `HR_05` (HMAC verify).
- `core/` — `db_ops.py` (INSERT-based `acquire_automation_lock` + heartbeat/TTL, `atomic_operation` savepoints), `scoring.py`, `copywriter.py` (Anthropic), `policy_engine.py`/`policy_sim.py`, `rate_budget.py`, `redis_streams.py`, `validators.py`.
- `services/` — `order_service.py` (idempotent `create_order` + savepoints), `fulfillment_service.py` (entitlements), `email_service.py` (outbox `email_key` idempotency, 3 retries), `approval_service.py` (24h expiry), `campaign_service.py` (ROAS/budget), `webhook_processor.py`, `kill_switch.py`.
- `channels/` — `base.py` is the framework (`import_channel_orders` shared path + abstract `push_fulfillment`); adapters: `shopify.py`, `shopee.py`, `lazada.py`, `tiktok_shop.py`, `amazon.py` + `marketplace_sync.py`, `platform_auth.py`, `supplier_pod.py`, `tracking_ingest.py`.
- `celery/` — `celery_app.py` 4 queues (`critical`/`default`/`email`/`reporting`), limits `soft 300s`/`hard 360s`, `acks_late=True`, `prefetch 1`, 24 beat entries (hourly-monitor `:00`, daily `06:00 UTC`, 5m email/outbox, 15m campaign, 30s agent consumers, etc.). Tasks in `celery/tasks/*.py`.
- `agents/` — `chief_of_staff.py`, `commerce_ops.py`, `channel_ops.py`, `sales.py`, `support.py`, `visionary.py`, `auto_remediation.py` + `event_handlers.py`.
- `finance/` / `pricing/` / `ads/` / `affiliate/` / `approvals/` — domain islands; keep boundaries — don't cross-import `graxia.*` wrappers.

## Conventions & Constraints
- All timestamps UTC, timezone-aware (`HR_25`). Financial mutations via audit/ledger path (`HR_10`, `HR_04`). Never `UPDATE` ledger — append only.
- Keep existing patterns: async SQLAlchemy, savepoint idempotency, automation locks with TTL/heartbeat for Celery tasks that sweep (`digital_fulfillment`, `commerce_ops` are locked).
- Standalone copy has no CI, no pre-commit, no `opencode.json` instructions — verify changes with `uv run pytest -q` and manual `celery` dry-run before claiming done.

## Verification
- After import/path fixes: `uv run pytest tests/ -q` (expect DB required; at least `test_validators`, `test_scoring` should pass without Postgres if mocked).
- No build step; no codegen. Env vars are the only config surface.

<!-- lean-ctx -->
## lean-ctx

Prefer lean-ctx MCP tools over native equivalents for token savings.
Full rules: @LEAN-CTX.md
<!-- /lean-ctx -->
