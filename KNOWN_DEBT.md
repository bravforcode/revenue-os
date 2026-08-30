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

- [ ] Wire AES-GCM via secret manager (Phase 0 uses fail-closed stub, PiiCryptoNotImplemented)
      - Decision: AES-GCM app-level for Phase 1-2, HashiCorp Vault at Phase 3+
      - See services/sea/pii_quarantine_service.py for the stub
- [ ] Extend ALL_EVENTS to 22 (include pre-existing approval.approved / approval.rejected)
      - Currently whitelisted in tests/test_sea_audit_event_names.py
      - Update schemas_pkg/sea_proof_to_profit.py + spec L289-291
- [ ] Recreate tests/test_tenant_resolution.py + tests/test_audit_chain_db.py
      - Deleted by automation between turn boundaries; coverage gaps remain
      - Original coverage: 5 + 4 tests respectively
- [ ] Run alembic upgrade head against dev DB
      - DB head currently: 003_add_oauth2_tables
      - Target: 004_sea_phase0 (creates 6 new tables)
- [ ] Strict JWT-only tenant resolution (spec L237-239)
      - Commit 87654a6 added X-Tenant-Id as fallback when no JWT present
      - Spec says "never trust X-Tenant-Id as the source of truth"
      - Decide: keep bot's design or restore strict (Phase 0 ships with bot's design)
- [ ] DATABASE_READONLY_URL for Phase 3 3-layer read-only enforcement
      - Phase 0/1/2 use app-level checks; Phase 3 needs real DB role
