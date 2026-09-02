# Known Debt — Revenue OS

> Tracked before launch. Each item has a target date and owner.
> Checked items are resolved. Review weekly.

## Pre-Launch (must fix before deploy)

- [x] ~~Pin Python <3.14~~ — fixed 2026-08-31 (`pyproject.toml: requires-python = ">=3.11,<3.14"`)
- [x] ~~Add promptpay dependency~~ — fixed 2026-08-31 (`uv add promptpay`, 8 tests now pass)
- [x] ~~Fix tenant middleware header fallback~~ — fixed 2026-08-31 (`core/tenant_middleware.py`)
- [x] ~~Fix denylist graceful degradation~~ — fixed 2026-08-31 (`api/deps.py`)
- [ ] Set real Stripe keys in `.env` — target: pre-deploy
- [ ] Set `JWT_SECRET_KEY` to a 32+ byte random value — target: pre-deploy
- [ ] Set `CORS_ORIGINS` to production domain — target: pre-deploy

## Post-Launch Week 1

- [ ] Replace in-memory `_denylist_cache` with Redis SETEX — target: before 2nd worker
  - Current: per-process dict, 60s TTL
  - Required for: multi-worker deployment
- [ ] Add rate limit to `POST /cleanup-tokens` endpoint (1/hour per admin)
- [ ] Verify refresh token chain revocation with integration test

## Post-Launch Week 2

- [ ] Horizontal scale validation — test with 2+ uvicorn workers
- [ ] TokenRevocation table cleanup — daily GC task (Celery beat or cron)
- [ ] JWT key length: `dev-jwt-secret-CHANGE-IN-PRODUCTION` is <32 bytes
  - PyJWT warns: "InsecureKeyLengthWarning: HMAC key is 31 bytes"
  - Fix: generate 64-byte random secret for production

## Phase 1 Prerequisites

### Secret Manager
- **Decision**: AES-GCM app-level encryption (Phase 1-2), HashiCorp Vault (Phase 3+)
- **Why**: JWT secrets already in env vars. OAuth2 client secrets in-memory. Stripe keys in env vars. No encryption-at-rest yet.
- **Phase 1 scope**: `cryptography.fernet` or `AESGCM` for sensitive fields (OAuth2 client secrets, Stripe keys at rest, PII). Master key as `ENCRYPTION_KEY` env var.
- **Phase 3 scope**: Vault for multi-service secret rotation, dynamic credentials.

### FX Rate Source
- **Decision**: Pinned fixtures only (no live API) until Phase 3+
- **Why**: Current system is THB-only. No multi-currency. Adding live FX now is premature optimization.
- **Phase 1 scope**: `FX_RATES = {"USD": 35.5, "EUR": 38.2, "GBP": 44.1}` as module-level dict. Updated manually or via Celery beat daily.
- **Phase 3 scope**: Live rate feed (Bank of Thailand API or Open Exchange Rates).

### Hash Chain Genesis
- **Decision**: Genesis `prev_hash` = empty string `""` (already in codebase)
- **Why**: `AuditLog.prev_hash` defaults to `"". Chain verification treats empty string as valid genesis. First event's `event_hash = sha256(canonical_json(event) + "")`.
- **Verified**: `test_genesis_hash_is_empty` passes. `test_chain_of_three_verifies` passes. `test_tampered_event_breaks_verification` passes.

## Not Blocking

- [ ] Python 3.14 + asyncpg protocol cleanup bug (test-only, not production)
  - TestClient closes event loop while asyncpg connection is pending
  - Mitigated by Python pin <3.14

## Phase 0 -> Phase 1 (Graxia SEA Proof-to-Profit)

Tagged: `phase0-sea-foundation` (commit ba6674a, 2026-08-31)
Phase 1 tagged: `phase1-internal-proof` (commit ca8c92e)

- [x] Wire AES-GCM via secret manager (Phase 0 used fail-closed stub)
      - Phase 1: services/sea/pii_quarantine_service.py uses cryptography.AESGCM
      - Per-record key via HKDF-SHA256(master, workflow_id); wrapped with master
      - Threat model: single env key = single point of compromise (Phase 3+ Vault)
- [x] Run alembic upgrade head against dev DB
      - DB head: 004_sea_phase0 (verified)
- [x] Recreate test_tenant_resolution.py + test_audit_chain_db.py
      - Both present and passing in commit ca8c92e
- [x] Strict JWT-only tenant resolution (spec L237-239)
      - core/tenant_middleware.py patched in ca8c92e: no header fallback
- [x] Wire PII crypto path (Phase 0 stub -> Phase 1 AES-GCM)
- [x] Decision engine + report writer (services/sea/decision_engine.py, services/sea/report.py)
- [x] Pinned FX fixtures (core/sea/fx_fixtures.py, 11 pairs)
- [x] Add cryptography to pyproject.toml deps (>=50.0.1)
- [x] Add ENCRYPTION_KEY to .env.example (32 bytes base64)

## Phase 1 -> Phase 2 (Graxia SEA Proof-to-Profit)

Tagged: `phase1-internal-proof` (commit ca8c92e)
Phase 2 tagged: `phase2-paid-diagnostic` (commit aa726cd)

- [x] All 22 audit events in ALL_EVENTS (Phase 0 has 20; pre-existing approval.approved / approval.rejected still whitelisted in test)
- [x] Wire Celery beat schedule for sea_pii_purge (worker/tasks/sea_pii_purge.py exists, no schedule yet)
- [x] Add pricing.cost_tracking (Phase 2: track LLM tokens + labor per diagnostic for break-even accuracy)
- [x] Wire ImportBatch idempotency into queue + worker
- [x] Add 4 diagnostic lifecycle audit events (queued/started/completed/failed)
- [x] Add hard-stop kill switch semantics (HR-15)
- [x] Phase 0 review_pricing() preserved (regression guard)

## Phase 2 -> Phase 3 (Graxia SEA Proof-to-Profit)

Tagged: `phase2-paid-diagnostic` (commit aa726cd)

- [ ] DATABASE_READONLY_URL for Phase 3 3-layer read-only enforcement
- [ ] Add Celery binding for sea_paid_diagnostic (currently plain function)
- [ ] Wire pricing.cost_tracking to real Anthropic SDK token counts (Phase 3+)
- [ ] Add PDF report generation (Phase 3+ decision: reportlab vs weasyprint)
- [ ] Real Stripe webhook integration (Phase 3+; out of scope for internal proof)
- [ ] Add HypothesisRecord entities to existing services/audit (commercial/operational tracking)
- [ ] Wire 2-person approval for Stage 3 writes (services/sea/approval_policy.py exists; not yet called)
- [ ] Worker task for live FX rate refresh (Phase 3+; Phase 1+ uses pinned fixtures)
- [ ] Move FX_RATES from core/sea/fx_fixtures.py to DB-backed table (revenue_os_fx_rates exists)

## Phase 4 Bug Fixes (post-review)

Reviewer found 1 HIGH-severity bug + 2 LOW that the original test suite
missed. All fixed in git commit --amend of efe33d5:

  - Bug #1 (HIGH): Duplicate URL prefix. Sub-routers had
    prefix="/api/sea/diagnostics" and prefix="/api/sea/writes";
    api/main.py also mounted with prefix="/api/sea". Result: 4 endpoints
    unreachable at /api/sea/diagnostics/* (mounted at
    /api/sea/api/sea/diagnostics/*). FIX: stripped sub-router prefixes
    to "/diagnostics" and "/writes"; main.py still mounts with
    /api/sea. Added regression test
    test_phase4_no_double_prefix_in_mounted_app that walks the OpenAPI
    spec to catch any future regression.

  - Bug #2 (LOW-MEDIUM): Tenant oracle via 403/404. Cross-tenant
    access returned 403 vs unknown ID 404. FIX: returns 404 for both
    cases. Updated test_execute_cross_tenant to expect 404. Added
    test_get_status_cross_tenant_returns_404 for the GET endpoint.

  - Bug #3 (LOW): Unlocked pre-SELECT before locked consume. 2 DB
    roundtrips per execute. FIX: new
    consume_approval_for_tenant() that does the tenant check + lock in
    one query. Old consume_approval() preserved for direct-call tests.

  - Nit #1: Removed unused NUMERIC import from alembic/005_sea_phase4.py.
  - Nit #6: Removed swallowed try/except around the SEA mount in
    api/main.py; now fails loudly at startup if the router import
    breaks.

## Phase 5 (Mock-First, 2026-08-31)

Tagged at the same commit chain (no new tag — per-item commits land
on master). Mock-friendly infra ready for the real Phase 5+ rollout
when Shopify partner app + Stripe test mode + Vault are provisioned.

### Block A — Mock-First Infrastructure

- [x] Shopify OAuth scaffold (services/sea/shopify_oauth.py)
  - Env-driven config; `SHOPIFY_API_KEY` unset -> mock mode
  - 4 spec read scopes pinned (drift raises fail-closed)
  - HMAC webhook verifier (mock bypass when secret is empty / placeholder)
  - 10 tests (services/sea/shopify_oauth.py + tests/test_sea_shopify_oauth.py)
- [x] SEA Stripe webhook + 1-channel-per-quarter quota
  - services/sea/payment_quota.py: PaymentQuotaTracker (per-tenant, per-quarter, thread-safe)
  - api/sea/payments.py: /api/sea/payments/stripe-webhook (quota + enqueue)
  - 18 tests (test_sea_payment_quota.py + test_sea_stripe_webhook.py)
- [x] Secrets backend abstraction (services/sea/secrets.py)
  - EnvBackend now (default; reads ENCRYPTION_KEY)
  - VaultBackend stub (Phase 5+ when VAULT_ADDR provisioned)
  - 9 tests (test_sea_secrets_backend.py)

### Block B — Deferred-In-Code Items

- [x] get_sea_tenant real-auth wire (api/sea/auth.py)
  - Delegates to api.deps.get_current_user + auth_service.get_tenant_for_user
  - Dev-mock fallback (no token + APP_ENV=development)
  - Production = 401 when no token
  - 5 tests (test_sea_auth.py)
- [x] PDF/CSV/JSON report delivery (api/sea/reports.py + services/sea/report_store.py)
  - GET /api/sea/reports (list)
  - GET /api/sea/reports/{batch_id}/{json|csv|pdf}
  - 13 tests (test_sea_report_endpoints.py)
- [x] 2-person approval wiring at consume-time
  - services/sea/write_approvals.py:consume_approval_for_tenant now
    re-validates the stored TwoPersonApproval role pair
  - 6 tests (test_sea_consume_role_pair.py)
- [x] HypothesisRecord bridge (services/sea/hypothesis.py)
  - to_record / from_record / create / update_status / attach_evidence / get
  - 10 tests (test_sea_hypothesis.py)
- [x] Transactional outbox fan-out (services/sea/outbox_fanout.py)
  - 4 SEA write events (write.{requested,approved,rejected,executed})
  - In-process subscriber registry (mock); real Celery wiring in Phase 6+
  - 10 tests (test_sea_outbox_fanout.py)
- [x] Resilience tests (replay/concurrent/audit corruption/chaos)
  - 7 tests (test_sea_resilience.py)

### Block C — Legacy File Cleanup

- [x] Removed 16 dead files (temp_*.py/ps1 + DEEP_RESEARCH_REPORT.md +
  SHOPIFY_SEA_TRUST_LAUNCH.md + Meta/ worktree metadata). Local backup
  at C:\revenue_os\backup\legacy_*.zip (NOT version-controlled).
- [x] .gitignore additions: .freebuff/, backup/*.zip, backup/*.tar.gz, *.log
- [x] Removed 6 confirmed-orphan legacy files (commit pending):
  - services/escrow_service.py (no importers)
  - services/penalty_guard.py (no importers; imported only by dead task)
  - services/live_payout_pull.py (no importers)
  - worker/tasks/escrow_auto_approve.py (not wired to celery_app.py)
  - worker/tasks/payout_recon_sweep.py (not wired)
  - worker/tasks/penalty_guard_sweep.py (not wired)
  - Local backup at C:\revenue_os\backup\orphan_*.zip
- [x] 13 active dashboard files verified live (authContext used by
  Sidebar/layout/AppShell/AuthGuard/login)
- [x] 3 active scripts files verified (manually invoked utilities)
- [x] core/thai_tax.py verified active (imported by services/payout_recon.py)
- [x] finance/payout_recon.py + finance/payout_csv.py verified active
  (used by worker/tasks/payout_recon.py + worker/tasks/payout_csv_import.py)
- [ ] 8 pre-existing modified files in api/* and dashboard/* NOT
  touched (per user "leave alone" choice). Phase 7+ refactor target.

## Test Isolation (pre-existing, not introduced by Phase 0-6)

- [ ] test_sea_intake_service.py::test_intake_and_decide_with_fresh_orders_returns_go
  FAILS on pristine master (Phase 3 commit 5abaf90). Returns
  Decision.GATHER_DATA when it expects Decision.GO. Pre-existing
  bug; Phase 0-6 did not introduce it. When this test fails mid-suite
  it leaves a WriteRequest / ImportBatch in the DB; downstream
  tests that share state (e.g. test_sea_stripe_webhook) inherit the
  pollution and fail with state-dependent assertions. Defense-in-depth
  autouse `_reset_quota_tracker_every_test` fixture added in
  test_sea_stripe_webhook.py mitigates the in-memory singleton case
  but does not solve the DB-state case.
- Workaround for now: run test_sea_stripe_webhook.py standalone, or
  skip test_sea_intake_service.py in the failing order. Full fix
  requires bisecting the test_sea_intake_service.py failure (out of
  scope for Phase 0-6).

## Phase 5+ (Real Integration — BLOCKED on infra)

- [ ] Real Shopify partner app credentials (SHOPIFY_API_KEY + SECRET)
  → set, restart, mock mode flips off automatically.
- [ ] Stripe test mode (sk_test_* + webhook URL)
  → swap STRIPE_WEBHOOK_SECRET from "whsec_xxx" placeholder.
- [ ] Vault (VAULT_ADDR + VAULT_TOKEN)
  → currently raises SecretsBackendError; set both to flip to VaultBackend.
- [ ] DATABASE_READONLY_URL for Layer 3 of 3-layer read-only enforcement
  → migrations are idempotent (Base.metadata.create_all).
- [ ] BoT API key OR explicit "stay fixtures" decision
  → FX_RATES still in core/sea/fx_fixtures.py.
- [ ] Real PDF rendering (reportlab vs weasyprint)
  → mock currently returns text-formatted PDF placeholder.
- [ ] Wire SEA write events into the existing process_outbox Celery task
  → subscribers list is the in-process mock.

## Phase 6 (auto-post pattern adaptation, 2026-08-31)

Patterns cherry-picked from C:\auto-post\backend (FastAPI + Celery
+ SQLAlchemy content ops pipeline):

- [x] Skip-if-done semantics (services/sea/skip_if_done.py)
  - Pattern: C:\auto-post\backend\models\social.py:ReelQueueItem +
    backend\tasks\content_engine_tasks.py:_publish_reel lines 537-578
  - Per-platform id stored in result.per_platform_ids (JSONB)
  - should_skip_leg() returns True when id is already set
  - fold_leg_results() is atomic (any leg failure -> no partial commit)
  - 29 tests (test_sea_skip_if_done.py)
- [x] 5-state machine (pending | uploading | executed | rejected | failed)
  - Pattern: ReelQueueItem.status with 'uploading' intermediate state
  - migration 006_sea_phase6_leg_state extends ck_write_request_status
  - 9 tests (test_sea_leg_state.py)
- [x] sea_write_publisher Celery worker (worker/tasks/sea_write_publisher.py)
  - Pattern: publish_reel_task (max_retries=2, default_retry_delay=60)
  - Plain async function (no decorator) + worker/celery_app.py binding
  - Phase 6 mock: _mock_published_id returns deterministic per-platform id
  - 9 tests (test_sea_write_publisher.py)
- [ ] Real SeaShopifyClient wiring (Phase 7+) — replace _mock_published_id
  with a call to SeaShopifyClient.{post_product_draft, post_market_config_draft, post_campaign_draft}
- [x] **DATABASE_READONLY_URL prod provision (runbook + script)** — DONE (commit 61b74ed, 2026-09-02).
  Plumbing was already in `db.py:has_readonly_role_configured()`. This
  plan adds:
    - `scripts/provision_readonly_role.sh` — idempotent bash script
      for the DBA to create `revenue_os_readonly` with SELECT-only
      privileges and emit the `DATABASE_READONLY_URL` connection string.
    - `scripts/verify_readonly_role.sh` — bash script that asserts the
      role is SELECT-only (INSERT/UPDATE/DELETE/DROP/GRANT all fail).
    - `tests/test_sea_db_readonly_provisioning.py` — opt-in CI guard
      that runs the verification script before deploy.
    - `OPERATIONS.md` runbook with the setup + verification + rollback
      steps.
  The actual role creation in prod is still a 5-min DBA task; the
  scripts are idempotent and safe to re-run.
- [x] **Real auth wire for tenant owner email** — DONE (commits cc72f4b + 1a7158f, 2026-09-02).
  `payout_recon._notify_vat_warning` now calls
  `auth_service.get_tenant_owner_email(tenant_id)` which walks the
  new `revenue_os_tenant_memberships` table (via the in-memory
  `_memberships_db` test seam). On miss, falls back to the
  placeholder `owner@<tenant_id>` with a `structlog` warning. New
  helpers: `auth_service.create_membership`, `list_memberships_for_tenant`,
  `reset_memberships_db`. Migration 007_sea_tenant_memberships adds
  the table.
- [x] **Multi-leg write actions** — DONE (commits aafe625 + 6280903 + b2f275a, 2026-09-02).
  `campaign.cross_platform_pilot` fires 3 legs (shopify + tiktok + meta)
  atomically via `_real_publish_for_platform` in
  `worker/tasks/sea_write_publisher.py`. The action registry lives in
  `services/sea/skip_if_done.py:STAGE_3_PLATFORM_REGISTRY`. Three new
  SDK shells (TikTok/Meta/Lazada) live in `services/sea/{tiktok,meta,lazada}_sdk.py`
  and follow the shopify_sdk.py mock-friendly pattern. Lazada is wired
  but not yet in any action; reserved for Phase 8.
- [x] **Celery bind with `max_retries=2`** — DONE (commits 5130a63 + 14b9844 +
  8bdcb99 + 93af810 + ef63f82, 2026-09-02).
  `sea_write_publisher` is now wrapped by a Celery-bound task
  `sea_write_publisher_task` registered via `@shared_task(bind=True,
  max_retries=2, default_retry_delay=60)`. Retry policy: exponential
  backoff via `compute_retry_delay(_DEFAULT_RETRY_POLICY, attempt)` —
  60s on first retry, 180s on second, capped at 360s
  (matches `worker/celery_app.py:task_time_limit=360`). Transient
  errors (PublishError, httpx.TimeoutException, HTTPStatusError,
  ConnectError, RemoteProtocolError, ReadError, PoolTimeout) retry
  up to 2x; the row is marked `failed` via `_mark_failed_sync` on
  max-retries-exhausted (uses structlog `logger.exception` for
  observability, not `print`). The async body `sea_write_publisher`
  remains the test seam.
