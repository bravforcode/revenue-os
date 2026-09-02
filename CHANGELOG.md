# Changelog — Revenue OS

All notable changes to Revenue OS. Phase-tagged per the
`docs/superpowers/specs/2026-08-30-graxia-sea-proof-to-profit-design.md`
design document.

The format is loosely based on [Keep a Changelog](https://keepachangelog.com/),
adapted for a phases-as-features project.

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

## Test Counts (cumulative)

- Phase 0: 95 tests
- Phase 1: 40 tests
- Phase 2: 39 tests
- Phase 3: 8 tests
- Phase 4: 6 tests
- Phase 5: 88 tests
- Phase 6: 47 tests
- Pre-existing: ~860 tests

**Total**: ~1183 tests; ~1079 pass cleanly + ~5 pre-existing fails
(test_sea_intake_service.py + downstream).
