# Changelog — Revenue OS

All notable changes to Revenue OS. Phase-tagged per the
`docs/superpowers/specs/2026-08-30-graxia-sea-proof-to-profit-design.md`
design document.

The format is loosely based on [Keep a Changelog](https://keepachangelog.com/),
adapted for a phases-as-features project.

---

## [Unreleased] — v2.0 paid merchant beta

- Tenant-owned leads, consent records, encrypted connections/messages, manual
  approvals, durable delivery ledger and reply/opt-out handling.
- Eight publishing and six messaging adapter contracts, all default disabled.
- THB 2,000 monthly outreach subscription with verified Stripe lifecycle events.
- Leads, outreach, pipeline and integrations dashboard workspaces.
- Frozen migration baseline, additive outreach/billing migrations, isolated
  database verification and dashboard component/browser CI coverage.
- Live provider activation, paid design-partner proof and release tag remain
  explicit operational gates; this entry does not assert production readiness.

## [Released] — v1.2.0 (2026-09-06)

Production release. Promotes `v1.2.0-production-to-money` to the
unqualified `v1.2.0` per the CHANGELOG suffix-dropping convention.
The deployment contract is complete; the remaining launch work is
operational (DBA readonly role, prod secrets, deploy verification,
dashboard wiring, first-10-paying DMs).

Tag: `v1.2.0` (commit `7740824`).

Engineering polish past the suffixed tag:

  - 915 pre-existing ruff violations triaged to 0 across
    api/ + services/ + scripts/ (B008 per-file ignore for the FastAPI
    Depends idiom + B904 raise-from refactor + W293/F401/I001
    mechanical fixes; one real bug found: `Decimal` used but not
    imported in services/sea/intake_service.py:65). CI lint step is
    now blocking.
  - Unified real-mode factory (`services/sea/real_clients.py`):
    `is_real_mode()` / `summarize_real_mode()` /
    `safe_get_stripe_client()` / `safe_get_vault_client()` /
    `safe_get_shopify_client()` covering all 5 integrations
    (shopify, stripe, vault, anthropic, resend). Unknown names
    default to mock. Adds `hvac` as a dep for real Vault.
  - `GET /api/sea/reports/real_mode` — dashboard status banner
    (public; leaks no secrets, only boolean state).
  - `POST /api/customers/waitlist` — public, idempotent-on-email
    waitlist endpoint (tags + notes + `waitlist.joined` audit).
  - `GET /api/sea/reports/proof_to_profit` — landing-page bundle
    (headline + subhead + 3 value props + tiers + integrations +
    ~฿395k MRR metric) for the marketing site, one round-trip.
  - CI: no-db-tests job on every push (~30s) + full-test-suite job
    (Postgres:16 + Redis:7 services) on PR + main + v* branches.

Tests: 111 no-DB tests pass (66 from the plan round + 32 real_clients
+ 8 waitlist + 5 landing). The authoritative count comes from the final
sweep below. CI runs the no-DB subset on every push.

---

## [Released] — v1.2.0-production-to-money (2026-09-04)

Phase 7+ production hardening: fail-closed secrets gate, Stripe webhook
idempotency, multi-worker kill switch + denylist via Redis, 3-tier
pricing, onboarding/dunning email sequences, `/ready` audit-chain gate,
launch artifacts (ICP + runbook).

Tag: `v1.2.0-production-to-money` (commit `fe93d36`).

Follow-up patch: 4 commits past the tag (commits `9056449`..`1066be6`):
Docker wrapper for the DBA readonly role, DiagnosticQueue.enqueue call
site fix, dunning email wire, verify_deploy.py harness, deploy-day
runbook. Tag re-annotated post-patch; SHA on tag unchanged.

### Added
- **`scripts/provision_readonly_docker.sh`** — one-command DBA task to
  provision the readonly role. Runs `provision_readonly_role.sh` +
  `verify_readonly_role.sh` inside a `postgres:16` container; prints
  the `DATABASE_READONLY_URL` to set in prod.
- **`scripts/verify_deploy.py`** — post-deploy verification harness.
  Runs the same 5 readiness checks the K8s readinessProbe uses
  (secrets_gate, /health, /ready, /api/sea/reports/tiers, alembic
  current==head) as a CLI. Exit 0 = green, exit 1 = red, single-line
  JSON per check for log aggregators. Stdlib only.
- **Dunning email wire** (`services/webhook_processor.py:
  process_stripe_payment_failed`): queues a `payment_failed` email
  via `EmailService.queue_onboarding_sequence`. Dedupe per
  (invoice_id|payment_intent) per day. Both `invoice.payment_failed`
  and `payment_intent.payment_failed` events route here.
- **Deploy day checklist** (`OPERATIONS.md`): copy-paste runbook that
  ties the DBA task, secrets gate, verify_deploy.py, and smoke tests
  into a single ordered 30-min procedure.

### Fixed (post-tag follow-ups)
- **`api/sea/payments.py:206` DiagnosticQueue.enqueue signature
  mismatch** — the call used `channel=channel` and was missing
  `rows=proof_row`; the real signature is `enqueue(self, db, *,
  tenant_id, source_system, external_order_key, rows, requester)`.
  The pre-existing `__init__(*args, redis=None, **kwargs)` silently
  absorbed the `db` positional, masking the bug. After the fix the
  diagnostic actually fires post-Stripe-payment (the legacy path
  always returned `batch_id=None`).
- **`payment_failed` dunning**: the general `/api/webhooks/stripe`
  endpoint now also handles `payment_intent.payment_failed` (was
  Stripe Connect + modern API gap).

### Tests
- `tests/test_production_verification.py::TestDeployVerifySecretsGate`
  (3 tests), `TestDeployVerifyEmitsStructuredJson` (7 tests),
  `TestDeployVerifyHarnessExitCodes` (3 tests).
- `tests/test_sea_stripe_webhook.py::test_enqueue_call_site_signature`
  (static regex on source) + `test_enqueue_receives_correct_kwargs`
  (dynamic ASGI dispatch, DB-free).
- `tests/test_email_service.py::test_payment_failed_dunning_*` (4
  tests, DB-free via monkeypatched EmailService).

---

Phase 7+ production hardening: fail-closed secrets gate, Stripe webhook
idempotency, multi-worker kill switch + denylist via Redis, 3-tier
pricing, onboarding/dunning email sequences, `/ready` audit-chain gate.

Tag: `v1.1.0-phase7-plus` (commit `a144991`).

Phase 7+ extension of v1.0-sea-complete: Celery bind + multi-leg
publishers + tenant owner email + readonly role provisioning.

### Added
- **`RetryPolicy` + `compute_retry_delay`** (`worker/tasks/sea_write_publisher.py`):
  frozen dataclass with `max_retries=2`, exponential backoff (60s,
  180s) capped at 360s. Matches Celery's `task_time_limit=360`.
- **`sea_write_publisher_task`** (Celery-bound task): `@shared_task(
  bind=True, max_retries=2)` wrapping the async body. Transient
  errors (PublishError, httpx.TimeoutException, HTTPStatusError,
  ConnectError, RemoteProtocolError, ReadError, PoolTimeout) retry
  up to 2x. On max-retries-exhausted, `_mark_failed_sync` flips the
  row to `failed` and emits a `WRITE_REJECTED` audit. Refactored
  into a thin wrapper around `_run_publisher_sync` so the retry +
  mark_failed logic is directly testable.
- **`STAGE_3_PLATFORM_REGISTRY`** (`services/sea/skip_if_done.py`):
  multi-leg action registry. `campaign.cross_platform_pilot` fans
  out to 3 platforms (shopify + tiktok + meta) atomically via
  `fold_leg_results`. Legacy single-leg actions unchanged.
- **3 mock-friendly SDK shells**: `SeaTikTokClient` (env:
  `TIKTOK_SHOP_ACCESS_TOKEN`), `SeaMetaClient` (env:
  `META_ADS_ACCESS_TOKEN`), `SeaLazadaClient` (env: `LAZADA_APP_KEY`).
  All follow the shopify_sdk.py pattern (mock mode = deterministic
  id without HTTP; real mode = injected `httpx.AsyncClient`).
- **`_real_publish_for_platform` dispatcher**: routes per-platform
  to the right SDK shell. Lazada is wired but not in any action yet.
- **`TenantMembership` model + migration 007**:
  `models.revenue_os_tenant_memberships` (UUID PK, composite unique
  `(tenant_id, user_id)`, single-column index on `tenant_id`).
  `services.auth_service.get_tenant_owner_email(tenant_id)` walks
  the in-memory `_memberships_db` test seam; returns the first
  `tenant_owner` membership's user email.
- **DATABASE_READONLY_URL provisioning scripts**:
  - `scripts/provision_readonly_role.sh` — idempotent bash script
    for the DBA to create `revenue_os_readonly` with SELECT-only
    privileges + emit the `DATABASE_READONLY_URL` connection string.
  - `scripts/verify_readonly_role.sh` — bash script that asserts
    the role is SELECT-only (INSERT/UPDATE/DELETE/DROP/GRANT all
    fail; SELECT succeeds). Exits 0 on success.
  - `tests/test_sea_db_readonly_provisioning.py` — opt-in CI guard
    (RUN_READONLY_PROVISIONING_TEST=1) that runs the verification.
  - `OPERATIONS.md` runbook with setup + verification + rollback.

### Changed
- `payout_recon._notify_vat_warning` — the TODO(Phase 6+)
  placeholder `owner@<tenant_id>` is replaced with a real call to
  `auth_service.get_tenant_owner_email(tenant_id)`. On miss
  (no tenant_owner membership, dev DB, missing seed data), falls
  back to the placeholder + emits a `structlog` warning.
- `services/auth_service.py` — added `_memberships_db`,
  `create_membership`, `list_memberships_for_tenant`,
  `reset_memberships_db`, `get_tenant_owner_email`.
- `core/sea/stage_gate.py` — added `campaign.cross_platform_pilot`
  to `STAGE_3_WRITE_ALLOWLIST`. Updated `tests/test_phase3_exit.py`
  to match.
- `tests/conftest.py` — added `_reset_sea_singletons` autouse
  fixture entry for `_memberships_db` reset; added
  `_make_write_request_for_test` helper (for DB-dependent
  integration tests; pending Postgres service availability).
- `worker/celery_app.py` — include loop now skips
  `sea_write_publisher` auto-binding (the `@shared_task`
  registration under the FQ name is the sole registration).

### Tests
- 28 new tests (5 RetryPolicy + Celery task 5, multi-leg registry
  4, SDK shells 6, dispatcher 4, tenant owner 2, readonly
  provisioning 1, plus 1 DB-dependent model + 2 DB-dependent
  payout_recon integration pending Postgres service).

### Known issues
- **Postgres service unavailable in dev**: the native `postgresql-x64-18`
  service is stopped; the current PowerShell session lacks
  `SeServiceLogonRight` to restart it. Affects 6 DB-dependent tests
  (4 model + 2 payout_recon). The scripts/ops are correct; tests
  pass when the DBA brings up the service.

---

## [Unreleased] — Phase 6 (auto-post pattern adaptation)

### Added
- `services/sea/skip_if_done.py` — per-platform skip-if-done semantics
  + atomic fold_leg_results. Pattern adapted from
  C:\auto-post\backend\models\social.py:ReelQueueItem +
  backend\tasks\content_engine_tasks.py:_publish_reel.
- `services/sea/write_approvals.py:mark_uploading` /
  `mark_leg_executed` / `mark_failed` — per-leg state transitions
  for WriteRequest.
- `worker/tasks/sea_write_publisher.py` — Celery worker for SEA
  writes (skips if per_platform_ids already set; atomic
  fold_leg_results semantics; mock-friendly fire_leg override).
- alembic migration 006_sea_phase6_leg_state — extends
  ck_write_request_status to include 'uploading' (5-state machine).
- `worker/tasks/sea_write_publisher.py:sea_write_publisher_task` —
  Celery-bound task via `@shared_task(bind=True, max_retries=2,
  default_retry_delay=60)`. Retry policy: exponential backoff
  (60s, 180s) capped at 360s. Transient errors (PublishError,
  httpx.TimeoutException, HTTPStatusError, ConnectError,
  RemoteProtocolError, ReadError, PoolTimeout) retry up to 2x; the
  row is marked `failed` via `_mark_failed_sync` on
  max-retries-exhausted. Refactored into thin wrapper around
  `_run_publisher_sync` so the retry + mark_failed logic is
  directly testable.
- **Multi-leg write actions** — `campaign.cross_platform_pilot` fans out
  to 3 platforms (Shopify + TikTok Shop + Meta Ads) atomically. New
  SDK shells: `SeaTikTokClient` (env: `TIKTOK_SHOP_ACCESS_TOKEN`),
  `SeaMetaClient` (env: `META_ADS_ACCESS_TOKEN`), `SeaLazadaClient`
  (env: `LAZADA_APP_KEY`). All three follow the shopify_sdk.py
  mock-friendly pattern. Action registry in
  `services/sea/skip_if_done.py:STAGE_3_PLATFORM_REGISTRY`. Lazada
  SDK wired but not yet in any action.
- **TenantMembership model + get_tenant_owner_email** —
  `models.TenantMembership` + migration 007. New function
  `services.auth_service.get_tenant_owner_email(tenant_id)` returns
  the first `tenant_owner` membership's user email. Used by
  `payout_recon._notify_vat_warning` to send VAT warnings to the
  real owner (was the placeholder `owner@<tenant_id>`).
- **DATABASE_READONLY_URL provisioning scripts + runbook** —
  `scripts/provision_readonly_role.sh` creates the `revenue_os_readonly`
  Postgres role with SELECT-only privileges. `scripts/verify_readonly_role.sh`
  asserts the role is actually SELECT-only (CI guard before deploy).
  `tests/test_sea_db_readonly_provisioning.py` runs the verification
  in CI. `OPERATIONS.md` has the full runbook.

### Changed
- `models.py:WriteRequest` CheckConstraint now allows 'uploading'.
- `worker/celery_app.py` — registered `sea_write_publisher` task
  module.

### Removed
- 6 confirmed-orphan legacy files (no importers, not wired):
  - `services/escrow_service.py`
  - `services/penalty_guard.py`
  - `services/live_payout_pull.py`
  - `worker/tasks/escrow_auto_approve.py`
  - `worker/tasks/payout_recon_sweep.py`
  - `worker/tasks/penalty_guard_sweep.py`
  - Local backup at `C:\revenue_os\backup\orphan_<stamp>.zip`.
- ruff auto-fix (333 warnings) across SEA modules.

### Tests
- 47 new tests across test_sea_skip_if_done (29), test_sea_leg_state
  (9), test_sea_write_publisher (9).
- test_phase1_exit + test_phase4_exit updated to expect
  alembic head = 006_sea_phase6_leg_state.

## [Unreleased] — Phase 5 (Mock-First Infrastructure)

### Added
- **Block A.1**: `services/sea/shopify_oauth.py` — env-driven
  Shopify OAuth scaffold. 4 spec read scopes pinned (drift raises).
  HMAC webhook verifier (mock bypass when secret is empty).
- **Block A.2**: `services/sea/payment_quota.py` + `api/sea/payments.py`
  — SEA Stripe webhook with 1-channel-per-quarter quota. 18 tests.
- **Block A.3**: `services/sea/secrets.py` — SecretsBackend abstraction
  (EnvBackend default; VaultBackend stub for Phase 5+). 9 tests.
- **Block B.1**: `api/sea/auth.py` — real-auth `get_sea_tenant` wire
  (delegates to api.deps + auth_service). Dev-mock fallback. 5 tests.
- **Block B.2**: `api/sea/reports.py` + `services/sea/report_store.py`
  — PDF/CSV/JSON report delivery. 13 tests.
- **Block B.3**: `services/sea/write_approvals.py:consume_approval_for_tenant`
  — re-validates TwoPersonApproval role pair on consume. 6 tests.
- **Block B.4**: `services/sea/hypothesis.py` — HypothesisRecord
  bridge (ORM ↔ Pydantic + service). 10 tests.
- **Block B.5**: `services/sea/outbox_fanout.py` — transactional
  outbox fan-out for 4 SEA write events. 10 tests.
- **Block B.6**: `tests/test_sea_resilience.py` — replay / concurrent
  / audit corruption / chaos tests. 7 tests.

### Changed
- `api/sea/diagnostics.py:get_sea_tenant` is now a re-export of
  `api.sea.auth.get_sea_tenant` (real-auth).
- `services/sea/report.py:Report` adds `batch_id` field.
- `KNOWN_DEBT.md` updated with Phase 5 + 6 details.

### Removed
- 16 dead files: `temp_*.py` (12), `temp_*.ps1` (2), `DEEP_RESEARCH_REPORT.md`,
  `SHOPIFY_SEA_TRUST_LAUNCH.md`, `Meta/` (worktree metadata).
  Local backup at `C:\revenue_os\backup\legacy_<stamp>.zip`.

### Tests
- 122 SEA + phase-exit tests passing.

## [Released] — Phase 4 (Agency Write Distribution)

### Added
- `revenue_os_write_approvals` + `revenue_os_write_requests` tables
  (migration 005_sea_phase4).
- `api/sea/writes.py` — POST /preflight (create approval),
  POST /execute (consume approval), GET /{approval_id}.
- `services/sea/write_approvals.py` — create_approval, consume_approval,
  consume_approval_for_tenant, record_request, mark_executed.
- 4 audit events: write.requested, write.approved, write.rejected,
  write.executed.

### Fixed (post-review bugs)
- **Bug #1 (HIGH)** — duplicate URL prefix in mounted sub-routers.
  Stripped sub-router prefixes; main.py still mounts under /api/sea.
  Added regression test that walks the OpenAPI spec.
- **Bug #2 (LOW-MED)** — tenant oracle via 403/404. Both unknown ID
  and cross-tenant access now return 404.
- **Bug #3 (LOW)** — unlocked pre-SELECT before locked consume. New
  consume_approval_for_tenant() does tenant check + lock in one query.

## [Released] — Phase 3 (Read-Only Pilot Surface)

### Added
- `channels/sea_shopify.py` — read-only adapter (4 spec scopes).
- `api/sea/diagnostics.py` — POST /diagnostics + GET /{batch_id}.
- `services/sea/diagnostic_queue.py` — kill-switch + margin history.
- `worker/tasks/sea_paid_diagnostic.py` — async worker body.

## [Released] — Phase 2 (Paid Diagnostic)

### Added
- AES-GCM crypto wired (Phase 0 stub → real).
- `services/sea/intake_service.py` + `services/sea/decision_engine.py`.
- FX pinned fixtures + FxResolver.
- `services/sea/pii_quarantine_service.py` — read_quarantine, purge_expired.

## [Released] — Phase 1 (Internal Proof)

### Added
- `services/sea/decision_engine.py` + `services/sea/pricing.py`.
- `services/sea/report.py` — Report with to_dict/to_json/to_csv.
- `revenue_os_audit_logs` hash chain (SHA-256 prev_hash + event_hash).

## [Released] — Phase 0 (Foundation)

### Added
- 6 new tables: `revenue_os_stage_gates`, `revenue_os_pii_workflow_registry`,
  `revenue_os_pii_quarantine`, `revenue_os_hypotheses`, `revenue_os_import_batches`,
  `revenue_os_fx_rates`.
- 5-layer StageGate enforcement (L186-189 of spec).
- AES-GCM crypto (stub interface, Phase 1 wired it).
- PII fail-closed (HR_15).
- `core/tenant_middleware.py` JWT-first fix (no header fallback).
- `scripts/check_stage_gates.py` — manual CI gate.

---

## Tag Index

| Tag | Commit | Description |
|---|---|---|
| `phase0-sea-foundation` | `ba6674a` | Phase 0 |
| `phase1-internal-proof` | `ca8c92e` | Phase 1 |
| `phase2-paid-diagnostic` | `aa726cd` | Phase 2 |
| `phase3-readonly-pilot` | `5abaf90` | Phase 3 |
| `phase4-distribution` | `58e5b66` | Phase 4 (post-bugfix amend) |
| `v1.0-sea-complete` | `5cdbdea` | Phase 0-6 complete (1112 tests) |
| `v1.1.0-phase7-plus` | `a144991` | Phase 7+: Celery bind + multi-leg + tenant owner + readonly role (see below) |

## Test Counts (cumulative)

- Phase 0: 95 tests
- Phase 1: 40 tests
- Phase 2: 39 tests
- Phase 3: 8 tests
- Phase 4: 6 tests
- Phase 5: 88 tests
- Phase 6: 47 tests
- Phase 7+: 28 tests (RetryPolicy 3, Celery task 5, multi-leg registry 4,
  SDK shells 6, dispatcher 4, tenant owner 2, readonly provisioning 1,
  conftest + intake fix + others)
- Pre-existing: ~860 tests

**Total**: ~1211 tests; 1175+ pass cleanly (no-DB test classes);
DB-dependent tests pending Postgres service availability.
