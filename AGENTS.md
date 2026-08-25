# AGENTS.md — Revenue OS Standalone

> Standalone snapshot of `graxia/packages/revenue_os` at `C:\revenue_os`. Origin: `C:\Users\menum\graxia os\graxia\packages\revenue_os` (345 files). Contains `README_STANDALONE.md` + `README_PHASE2.md` for provenance. NOW RUNNABLE: uv project (`pyproject.toml`+`uv.lock`), `alembic/` scaffolding, `docker-compose.yml` (PG16+Redis7), local `graxia/` shim with identity-pinning, `api/main.py`, `worker/` (renamed from `celery/`). Full suite: 357 tests green against live PG+Redis.

## Stack
- Python 3.11+ (dev machine runs 3.14 via uv), FastAPI, SQLAlchemy 2 async+asyncpg, Celery+Redis, Anthropic Claude, Resend.
- `pyproject.toml` + `uv.lock` are canonical; `requirements.txt` kept for reference. Install: `uv sync --extra dev`.
- ruff config exists in pyproject (`ruff check .`); pytest config in `[tool.pytest.ini_options]` with **`pythonpath = [".."]`** — tests import as `revenue_os.*` (4-level depth required by task modules' relative imports).

## Setup & Env
```powershell
cd C:\revenue_os
copy .env.example .env   # dev defaults already match docker-compose.yml
docker compose up -d     # postgres:16 + redis:7 (graxia/graxia, db graxia_dev)
docker compose exec -T postgres psql -U graxia -d graxia_dev -c "CREATE DATABASE revenue_os_test;"  # once, for pytest
uv sync --extra dev
```
- `alembic.ini` + `alembic/env.py` exist and resolve metadata through the shim (`graxia.packages.revenue_os.models`); no migration versions committed yet (`alembic/versions/*.py` gitignored) — schema for tests comes from `Base.metadata.create_all` in conftest.
- `db.py` dual mode: tries monorepo `app.database` (absent here) → falls back to `DATABASE_URL` engine. `get_db_session()`/`get_db()` auto-commit/rollback.

## Running
- API: `uv run uvicorn api.main:app --reload` → `/health`, `/api/{orders,products,webhooks,customers,analytics,checkout}` (18 paths).
- Celery — task modules need 4-level package depth (`from ...db`), so run from the PARENT dir (or set `PYTHONPATH=C:\`). Use uv's venv, not global python:
  ```powershell
  cd C:\ ; uv run --project C:\revenue_os python -m celery -A revenue_os.worker.entrypoint:app worker --loglevel=info
  cd C:\ ; uv run --project C:\revenue_os python -m celery -A revenue_os.worker.entrypoint:app beat  --loglevel=info
  ```
  Beat task names are `revenue_os.worker.tasks.*` (25 entries); `create_revenue_os_celery_app` binds each module's stem-named runner function explicitly (modules have NO decorators).

## Tests — Gotchas
- 61 files in `tests/` (357 tests); fixtures in `tests/conftest.py`. `TEST_DATABASE_URL` = `$DATABASE_URL` with last path segment replaced by `revenue_os_test` (default `postgresql+asyncpg://graxia:graxia@localhost:5432/revenue_os_test`). Requires live Postgres + Redis (`docker compose up -d`).
- `tests/conftest.py` `test_engine` creates/drops all tables via `Base.metadata`; `db_session` deletes rows in `reversed(Base.metadata.sorted_tables)` order per test then yields — don't wrap in outer transaction (services commit internally). Drop swallows `CircularDependencyError` from FK cycle `revenue_os_ai_drafts`↔`revenue_os_approvals` — intentional.
- **Module identity is pinned, not dual**: under pytest everything imports as `revenue_os.*`; the local `graxia/` shim pins `models/enums/db/constants/schemas` + every `worker/tasks/*` to ONE module object across `revenue_os.*`, `graxia.packages.revenue_os.*`, `graxia.pkgs.revenue_os.*` (see `graxia/packages/revenue_os/__init__.py`). If you add a stateful module imported under both names, add it there.
- Monkeypatch string targets in tests use the CANONICAL form (`revenue_os.agents.*`) — graxia-form targets would patch a duplicate module.
- Beat task names are `revenue_os.worker.tasks.*`; registration happens in `create_revenue_os_celery_app` (modules have no decorators).
- Mock fixtures: `mock_resend_client`, `mock_anthropic_client` in conftest. No external API calls in tests. Known flaky-under-load: `test_process_outbox_publishes_events` (redis stream timing; passes solo).
```powershell
uv run pytest tests/test_validators.py -v   # minimal import check
uv run pytest tests/ -q                     # full suite — needs Postgres+Redis running
uv run pytest tests/test_order_idempotency.py -v  # single-file example
```

## Architecture — Where to Edit
- `models.py` — single source for 44 tables, all `__tablename__ = revenue_os_*` (Order, LedgerEntry, Entitlement, Subscription, Product, WebhookEvent, etc.; 6 tables lack the prefix: outbox_events, bwcp_messages, lead_score_history, prompt_versions, campaign_budget_snapshots, attribution_summaries). Imports `Base` from `graxia.database` — keep table args / constraints intact; idempotency via `(platform, platform_order_id)` unique constraint.
- `enums.py` / `constants.py` — source of truth for `StrEnum`s (OrderStatus, DeliveryStatus, ChannelType, etc.) and `HR_01–HR_26` hard rules + thresholds (`CAMPAIGN_BUDGET_WARNING 0.8`, `CRITICAL 0.95`, `WEBHOOK_TIMEOUT 30s`, `INCIDENT_AUTO_RESOLVE 30d`). Respect `HR_04` (ledger append-only), `HR_03` (orders require idempotency keys), `HR_05` (HMAC verify).
- `core/` — `db_ops.py` (INSERT-based `acquire_automation_lock` + heartbeat/TTL, `atomic_operation` savepoints), `scoring.py`, `copywriter.py` (Anthropic), `policy_engine.py`/`policy_sim.py`, `rate_budget.py`, `redis_streams.py`, `validators.py`.
- `services/` — `order_service.py` (idempotent `create_order` + savepoints), `fulfillment_service.py` (entitlements), `email_service.py` (outbox `email_key` idempotency, 3 retries), `approval_service.py` (24h expiry), `campaign_service.py` (ROAS/budget), `webhook_processor.py`, `kill_switch.py`.
- `channels/` — `base.py` is the framework (`import_channel_orders` shared path + abstract `push_fulfillment`); adapters: `shopify.py`, `shopee.py`, `lazada.py`, `tiktok_shop.py`, `amazon.py` + `marketplace_sync.py`, `platform_auth.py`, `supplier_pod.py`, `tracking_ingest.py`.
- `worker/` (renamed from `celery/` — do NOT name a top-level dir `celery`, it shadows the pip package) — `celery_app.py` 4 queues (`critical`/`default`/`email`/`reporting`), limits `soft 300s`/`hard 360s`, `acks_late=True`, `prefetch 1`, 25 beat entries. Tasks in `worker/tasks/*.py` (plain runner functions named after the module stem; registered by the factory).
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
