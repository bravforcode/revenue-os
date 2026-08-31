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
