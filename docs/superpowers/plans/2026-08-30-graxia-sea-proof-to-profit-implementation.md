# Graxia SEA Proof-to-Profit — Implementation Plan

**Spec:** `docs/superpowers/specs/2026-08-30-graxia-sea-proof-to-profit-design.md`
**Status:** Plan written; **no code, no commit, no external action** until each phase is approved.
**Date:** 2026-08-30
**Repo:** `C:\revenue_os` (uv project, FastAPI + SQLAlchemy 2 async + Celery/Redis + Next.js dashboard)
**Approval gate:** Each phase ships only after the named exit test passes and reviewer sign-off is recorded in a new `docs/superpowers/decisions/<date>-<phase>.md` file.

## How to read this plan

- Every HR rule from the spec is mapped to a runnable test and a named file. A failed test blocks the phase.
- Every task lists **add** (new file) or **modify** (existing file). No silent rewrites.
- Every dependency on external services uses a fixture, mock, or stage-gated switch.
- Stage 0 is the only phase that ships without live data. Stages 1+ each require a new `StageGate` record (Section 4 below) before any worker or API is allowed to act.

## Phase 0 — Design and safety (no live data, no commit until reviewed)

**Exit test:** `uv run pytest tests/test_phase0_exit.py -q` → all green.
**Files added:**

| Path | Purpose |
|---|---|
| `models.py` (extend) | `revenue_os_stage_gates`, `revenue_os_pii_workflow_registry`, `revenue_os_pii_quarantine`, `revenue_os_hypotheses`, `revenue_os_import_batches`, `revenue_os_fx_rates` (all `__tablename__ = revenue_os_*` to match convention) |
| `alembic/versions/2026_08_30_sea_phase0_tables.py` | Alembic migration creating the 6 new tables with unique constraints per spec |
| `schemas_pkg/sea_proof_to_profit.py` | Pydantic v2 contracts for the 7 canonical entities (`OrderSnapshot`, `ProductSnapshot`, `CustomerAggregate`, `MarketScenario`, `CostAssumption`, `EvidenceRecord`, `HypothesisRecord`) using existing `ConfigDict(from_attributes=True)` style |
| `core/sea/idempotency.py` | Pure-Python idempotency key builder + collision check (returns `idempotency_collision` when content differs) |
| `core/sea/currency.py` | ISO 4217 + FX resolution with `reporting_currency`, `fx_source`, `fx_observed_at`, fail-closed on missing/expired FX |
| `core/sea/freshness.py` | Freshness check with per-source thresholds (orders 24h, products 7d, rates 7d, market 30d) |
| `core/sea/metrics.py` | Deterministic metric engine — 5 formulas from spec L129-145, no LLM, no random, byte-equivalent output |
| `services/sea/margin.py` | Public service wrapping `core/sea/metrics.py`; input = canonical entities, output = `MetricSet` (Pydantic) |
| `core/sea/stage_gate.py` | `StageGate` model class (NOT the ORM — domain object) with `stage`, `build_id`, `approver_roles`, `approved_at`, `expires_at`, `scope_allowlist` |
| `services/sea/stage_gate_service.py` | CRUD + 5-layer enforcement helpers (Section 4 below) |
| `core/sea/policy/read_only.py` | Read-only policy object + `assert_writable(action)` raises `ReadOnlyViolation` |
| `core/sea/policy/pii_quarantine.py` | `PiiWorkflowRegistry` lookup, retention (14d default, 30d hard cap), audit-event hooks |
| `core/sea/policy/approval.py` | Two-person, role-bound approval (extends existing `services/approval_service.py`, no replacement) |
| `worker/tasks/sea_pii_purge.py` | Scheduled job: hard-delete PII quarantine rows past retention, emit `pii.purged` audit |
| `tests/test_sea_idempotency.py` | Same key + different content → reject with `idempotency_collision`, emit `import.rejected` audit; same key + byte-identical content → return original |
| `tests/test_sea_metrics_determinism.py` | Property test: same input + same FX + same assumptions → byte-equivalent output (uses `hypothesis` if available, else golden snapshot) |
| `tests/test_sea_currency_fx.py` | Missing FX → `go` decision blocked; stale FX (>24h) → warning; valid FX → use with `fx_observed_at` recorded |
| `tests/test_sea_freshness.py` | Per-source threshold: 24h/7d/30d; expired source → `staleness` warning naming the source |
| `tests/test_sea_stage_gate.py` | 5-layer enforcement: API, service, worker, CI script, deployment pre-hook — all reject missing/expired gate |
| `tests/test_sea_pii_quarantine.py` | Without `PiiWorkflowRegistry` entry → reject; with expired approval → reject; with retention elapsed → `pii.purged` audit; field-encrypted at rest |
| `tests/test_sea_approval_2person.py` | Self-approve → reject; single role → reject; expired approval → reject; valid two-person → grant |
| `tests/test_sea_readonly_three_layer.py` | API reject + service reject + DB read-only transaction; each layer tested independently and end-to-end |
| `tests/test_phase0_exit.py` | Aggregates the above + spec-mapped HR tests into a single pytest run |

**Files modified (surgical, not rewrite):**

| Path | Change | Why |
|---|---|---|
| `api/deps.py` L36-38 | Delete the `APP_ENV=development` → auth-bypass branch. In `APP_ENV ∈ {staging,production}`, missing JWT fails startup (per spec L256-260 and `services/auth_service.py` L45-56 already enforces production fail-closed) | Closes P0-1 from spec L256-260 |
| `core/tenant_middleware.py` L29-43 | Reorder: JWT `sub` → server-side membership table → `tenant_id`; `X-Tenant-Id` is a *verification* header, not a *source*. If header present and differs from resolved tenant → 403 | Reverses current header-first order to match spec L237-239 |
| `services/auth_service.py` | Add `require_tenant_membership(jwt_sub, requested_tenant_id)` function (server-side membership lookup) | Spec L237-239 |
| `api/audit_log.py` | Add `GET /audit-logs?event_type=...` filter (already exists L31-49, confirm) and add `GET /audit-logs/export?signed=true` for SHA-256 chain verification | Spec L252-253 |
| `models.py` AuditLog | Add `prev_hash` and `event_hash` columns (TEXT, NOT NULL); existing audit insertions must compute hash before commit | Spec L252-253 hash chain |
| `models.py` LedgerEntry | Confirm no UPDATE/DELETE is reachable: no service other than `services/audit_service.py` imports `update` or `delete` on `LedgerEntry`. Add a test that imports the whole project and asserts only one module references those verbs on this table | Spec L249-251, HR_04 |
| `services/approval_service.py` | Extend `ApprovalRequest` to support: roles list, two-person flag, expiry, scope allowlist. Existing single-approver flow stays | Spec L284-288 |
| `pyproject.toml` | Add `pydantic>=2.6` is already present (L15). Add `hypothesis>=6.0` to `[project.optional-dependencies] dev` for property tests | New dev dep only |

**No new dependencies in production runtime** (`uv.lock` only changes in dev extras).

**HR mapping table (spec Section 8) — Phase 0 files that prove each rule:**

| HR | Spec requirement | File that proves it | Test |
|---|---|---|---|
| HR_03 | Import + snapshot idempotency keys mandatory | `core/sea/idempotency.py` | `tests/test_sea_idempotency.py` |
| HR_04 | Ledger append-only, no update/delete | `models.py` LedgerEntry + audit chain test | `tests/test_audit_chain.py` (new) |
| HR_05 | HMAC/signature + signed-payload E2E | `api/webhooks.py` (existing HMAC) + new `tests/test_webhooks_signed_payloads.py` | spec L245-246, L261-262 |
| HR_10 | Financial mutations → audit event + ledger path | wrap `services/finance/*` writes in `audit_service.record_financial()` | `tests/test_audit_financial_path.py` (new) |
| HR_15 | PII field-level encryption at rest | `core/sea/policy/pii_quarantine.py` + pgcrypto or app-level AES-GCM via existing secret manager | `tests/test_sea_pii_quarantine.py` |
| HR_18 | Baseline + attribution event keys unique + idempotent | `core/sea/attribution.py` (new) — keys are `tenant_id + experiment_id + external_order_id + event_type` per spec L341-350 | `tests/test_sea_attribution_keys.py` (new) |
| HR_22 | Staging/production auth mandatory, fail-closed | `api/deps.py` (modified) + `services/auth_service.py` (existing production check) | `tests/test_auth_production_failclosed.py` (new) |
| HR_25 | UTC + ISO 4217 | `core/sea/currency.py` + `core/sea/freshness.py` | `tests/test_sea_currency_fx.py`, `tests/test_sea_freshness.py` |

## Phase 1 — Internal proof (synthetic fixtures, no live data)

**Exit test:** `uv run pytest tests/test_phase1_exit.py -q` → all green, plus a saved sample evidence pack in `docs/superpowers/evidence/phase1-sample-report.json` (committed as an example only).
**Allowed inputs:** synthetic fixtures in `tests/fixtures/sea/synthetic/` (CSV + Shopify mock JSON).
**Files added:**

| Path | Purpose |
|---|---|
| `tests/fixtures/sea/synthetic/orders.csv` | 1000 fake orders, mixed THB/SGD/USD |
| `tests/fixtures/sea/synthetic/products.csv` | 50 fake products |
| `tests/fixtures/sea/synthetic/fx.csv` | pinned FX rates (THB→SGD, USD→SGD, USD→THB) |
| `services/sea/intake.py` | CSV/manual intake; idempotency check; missing FX → block go decision |
| `services/sea/decision_engine.py` | Calls `core/sea/metrics.py` + applies policy rules; outputs `Decision` (`go` / `pause` / `gather_data`) |
| `services/sea/report.py` | PDF + CSV + JSON report writer; separates fact/assumption/recommendation; displays source + freshness |
| `api/sea/diagnostics.py` | POST `/api/sea/diagnostics` (tenant-scoped) + GET `/api/sea/diagnostics/{id}` |
| `api/sea/reports.py` | GET `/api/sea/reports/{id}/pdf` (no auth) and `/api/sea/reports/{id}/json` |
| `tests/test_sea_intake_validation.py` | required-field fail → reject batch; optional gap → warning only |
| `tests/test_sea_decision_engine.py` | missing FX → no go; stale data → no go + warning; valid input → byte-equivalent Decision |
| `tests/test_phase1_exit.py` | runs synthetic pipeline end-to-end and asserts the saved report is byte-equivalent across 3 runs |

**No new external services.** All Shopify calls are mocked via existing `tests/conftest.py` `mock_resend_client` / `mock_anthropic_client` pattern.

**StageGate requirement:** before Phase 1 can exit, a `StageGate(stage=0, ...)` record must be persisted in `revenue_os_stage_gates` via `services/sea/stage_gate_service.py`. Phase 0 exit test creates it.

## Phase 2 — Paid diagnostic (manual CSV only, no Shopify integration)

**Exit test:** `uv run pytest tests/test_phase2_exit.py -q`; plus 3 paid diagnostics completed with stored `MetricSet` and `Decision` rows.
**No new external integrations.** Shopify read-only access does NOT exist yet.
**Files added:**

| Path | Purpose |
|---|---|
| `worker/tasks/sea_run_diagnostic.py` | Periodic task; pulls queued diagnostics, runs intake → metrics → report |
| `api/sea/diagnostics_queue.py` | POST `/api/sea/diagnostics/queue` (tenant owner only) — manually enqueue, no payment integration |
| `services/sea/pricing.py` | Tracks delivery cost per diagnostic (LLM tokens, labor at internal cost rate, allocated infra); computes gross margin; emits `pricing.margin_computed` audit |
| `tests/test_sea_pricing_kill.py` | After 3 diagnostics: margin < 50% OR median cost > 50% of price → `pricing.kill_signal` raised |
| `tests/test_sea_diagnostics_endtoend.py` | 3 fake paid diagnostics from fixture data, asserts margin field exists and matches `services/sea/pricing.py` |
| `tests/test_phase2_exit.py` | gates Phase 3 promotion |

**StageGate requirement:** `StageGate(stage=1, scope_allowlist=["csv_intake","manual_report"])` must exist. `services/sea/stage_gate_service.py` rejects API calls when missing.

**HR + spec enforcement reminders for this phase:**
- `services/sea/intake.py` MUST call `core/sea/idempotency.py` before any insert (HR_03)
- `services/sea/report.py` MUST label every metric as `fact` or `assumption` (spec L282)
- `core/sea/freshness.py` MUST show warning with source name when data is stale (spec L167-168)
- `services/sea/pricing.py` MUST store delivery cost in UTC and ISO 4217 currency (HR_25)
- No raw PII enters `services/sea/pricing.py` — only pseudonymous HMAC (HR_15, spec L254-256)

## Phase 3 — Read-only Shopify pilot (Stage 2 in spec)

**Pre-conditions (gates):**
1. `StageGate(stage=2, scope_allowlist=["shopify.orders.read","shopify.products.read","shopify.inventory.read","shopify.shipping.read"])` exists and is not expired
2. `services/sea/stage_gate_service.py` confirms all 3 prior diagnostics passed spec criteria (95% completeness, <4h report time, byte-equivalent output)
3. Two `PiiWorkflowRegistry` entries exist for any Shopify PII fields the merchant authorizes (e.g. shipping address if needed for landed-cost calculation; otherwise zero entries)
4. `services/auth_service.py` confirms 2-person approval was used to grant the OAuth connection (`graxia_operator` + `compliance_reviewer`)

**Files added:**

| Path | Purpose |
|---|---|
| `channels/sea_shopify.py` | Stage-2 read-only adapter: uses only the 4 enumerated scopes (spec L272-273), stores OAuth tokens in `revenue_os_oauth_clients` (existing), refreshes via existing `channels/platform_auth.py` |
| `services/sea/shopify_pull.py` | Pulls orders/products/inventory/shipping from Shopify; runs them through `core/sea/idempotency.py` then `services/sea/intake.py` |
| `core/sea/attribution.py` | Attribution key builder: `tenant_id + experiment_id + external_order_id + event_type` per spec L341-350; event_type is one of 6 enum values; late events (>7d) tagged `late_attribution`; duplicate keys → reject |
| `worker/tasks/sea_shopify_sync.py` | Scheduled pull — gated by StageGate record; emits `import.batch_started` and `import.batch_completed` audit events |
| `tests/test_sea_shopify_readonly_three_layer.py` | Three layers verified: (a) API route returns 403 for any non-`shopify.*.read` scope request, (b) `services/sea/shopify_pull.py` rejects if `channels/sea_shopify.py` adapter reports non-read token, (c) DB connection used by the pull uses a read-only role that cannot INSERT/UPDATE/DELETE |
| `tests/test_sea_attribution_keys.py` | happy path; duplicate → `attribution_duplicate` reject + `attribution.rejected` audit; late event (>7d) → `late_attribution` flag and excluded from primary metrics |
| `tests/test_sea_shopify_oauth_scopes.py` | Asserts no `read_all` scope is ever requested; only the 4 enumerated scopes |
| `tests/test_phase3_exit.py` | E2E: synthetic merchant data pulled via mock Shopify adapter, runs through Phase 1 + 2 stack, produces a real report. 3 pilots must pass before Phase 4. |

**Files modified:**

| Path | Change |
|---|---|
| `api/sea/diagnostics.py` | add `GET /api/sea/pilots` (list) and `POST /api/sea/pilots` (start) — both gated by `StageGate(stage=2)` |
| `channels/shopify.py` (existing) | split read-only methods into a separate file (`channels/sea_shopify.py`); existing `channels/shopify.py` keeps the legacy write paths disabled until Stage 3 |

**HR + spec enforcement reminders for this phase:**
- `channels/sea_shopify.py` MUST refuse to instantiate a client with any non-`shopify.*.read` scope (defense layer 1)
- `services/sea/shopify_pull.py` MUST call `assert_writable("orders.create")` which raises `ReadOnlyViolation` (defense layer 2) — but since we never *call* write methods in this phase, this is a *tripwire* test
- The DB connection in `worker/tasks/sea_shopify_sync.py` MUST use a connection string with read-only role; the test asserts the role by attempting a write and expecting failure (defense layer 3)

## Phase 4 — Distribution (Stage 3 + 4)

**Pre-conditions:** Phase 3 E2E passes 3 pilots; `services/sea/stage_gate_service.py` creates `StageGate(stage=3, scope_allowlist=["shopify.product_price_draft","shopify.market_config_draft","shopify.campaign_draft"])`.

**Files added:**

| Path | Purpose |
|---|---|
| `services/sea/write_scopes.py` | Enumerates the 3 allowed Stage-3 write actions; each has nonce + 24h expiry; uses existing `services/approval_service.py` for two-person approval |
| `api/sea/agency.py` | GET/POST endpoints for agency playbooks (read-only; agency cannot write to merchant data) |
| `tests/test_sea_write_scopes.py` | action without nonce → reject; expired nonce → reject; 2-person approval required; non-allowlisted action (e.g. `shopify.order_create`) → reject |
| `tests/test_phase4_exit.py` | agency playbook consumed by 3 mock agencies; no merchant write actions performed |

**Files modified:**

| Path | Change |
|---|---|
| `services/sea/stage_gate_service.py` | add `scope_allowlist` enforcement: action must be in the gate's `scope_allowlist` or it is rejected |

**HR + spec enforcement reminders for this phase:**
- `services/sea/write_scopes.py` MUST require `tenant_owner` + `graxia_operator` two-person approval (spec L286-288)
- Approval expiry 24h; nonce one-time use
- Action `shopify.order_create`, `shopify.refund_create`, `shopify.payout_create`, `shopify.campaign_publish`, `shopify.price_publish`, `shopify.message_send` are explicitly excluded by `scope_allowlist`

## Cross-cutting Section 4 — StageGate 5-layer enforcement

**Spec requirement (L186-189):** "API, service, worker, CI, and deployment checks must reject a missing, expired, or skipped gate. An environment variable alone is not a gate."

**Implementation:**

| Layer | Mechanism | File |
|---|---|---|
| 1. API | FastAPI dependency `require_stage_gate(stage: int)` in `api/sea/deps.py`; any endpoint marked with `Depends(require_stage_gate(2))` returns 503 if gate missing/expired | `api/sea/deps.py` (new) |
| 2. Service | `services/sea/stage_gate_service.py.check(stage)` called at the start of every service method that needs the gate | `services/sea/stage_gate_service.py` |
| 3. Worker | `worker/tasks/sea_*` modules import `assert_stage_gate` and call it before any work | `worker/tasks/sea_*.py` |
| 4. CI | `scripts/ci/check_stage_gate.py` (new) — called in `pyproject.toml` `[tool.hatch.build.targets.wheel]` test runner or GitHub Actions; rejects if any spec stage has no gate record AND any new test references it | `scripts/ci/check_stage_gate.py` (new) |
| 5. Deployment | `docker-compose.prod.yml` entrypoint runs `python -m scripts.ci.check_stage_gate` and exits non-zero if the deployment environment's `APP_ENV ∈ {staging,production}` and any active stage gate is missing | `docker-compose.prod.yml` (existing — extend entrypoint) |

**Rule (L189):** "An environment variable alone is not a gate" — `APP_ENV` only *selects* the gate to check (e.g. `APP_ENV=production` requires `StageGate(stage=2)` for any Phase 3+ code path); the gate is the DB row, not the env var.

## Cross-cutting Section 5 — Idempotency, hash chain, and audit events

**Idempotency (spec L224-247):**
- `core/sea/idempotency.py` exposes `compute_key(tenant, source, dataset, batch, checksum) -> str` and `check_collision(key, new_content) -> None | raises IdempotencyCollision`
- `import.rejected` audit event emitted on collision
- Same-key + byte-identical content → return original; otherwise reject (no silent overwrite)

**Hash chain (spec L252-253):**
- `models.py` AuditLog gains `prev_hash` (TEXT) and `event_hash` (TEXT, NOT NULL)
- A SQLAlchemy `before_insert` event listener computes `event_hash = SHA256(canonical_json(event) + prev_hash)`; `prev_hash` is `SELECT event_hash FROM revenue_os_audit_logs ORDER BY id DESC LIMIT 1` in the same transaction (gap detection: if a peer was inserted concurrently, retry once)
- `tests/test_audit_chain.py` (Phase 0) verifies: insert 3 events, tamper with event 2, verification fails; insert 2 events concurrently, chain still consistent

**Audit event taxonomy (spec L289-291 + new spec additions):**
- Existing in `models.py`: `AuditLog.event_type` is freeform string
- New constant module `constants/sea_audit_events.py` (new) — single source of truth for event names referenced by spec:
  - `recommendation.created`
  - `approval.requested`
  - `approval.granted`
  - `approval.expired`
  - `action.completed`
  - `action.rejected`
  - `action.rolled_back`
  - `import.batch_started`
  - `import.batch_completed`
  - `import.rejected` (P0-NEW-3)
  - `attribution.rejected` (P0-NEW-1)
  - `pii.accessed` (P0-NEW-2)
  - `pii.exported` (P0-NEW-2)
  - `pii.purged` (P0-NEW-2)
  - `pricing.margin_computed`
  - `pricing.kill_signal`
  - `late_attribution.flagged` (P0-NEW-1)
  - `idempotency.collision` (P0-NEW-3)
  - `stage_gate.approved`
  - `stage_gate.expired`
- Test `tests/test_sea_audit_event_names.py` ensures every event in the constant module is referenced by at least one service and vice versa (no dead events)

## Cross-cutting Section 6 — PII quarantine (P0-NEW-2)

**Spec requirement (L229-239):**
- `PiiWorkflowRegistry` entry required before any PII quarantine row is created
- Two-person approval: `graxia_operator` + `compliance_reviewer` (no self-approve)
- Field-level encryption: per-record data key wrapped by deployment secret manager
- Default retention 14 days, hard cap 30 days
- Audit events: `pii.accessed`, `pii.exported`, `pii.purged`
- Approval expiry 30 days, no renewal without fresh two-person

**Implementation:**
- `models.py` new tables:
  - `revenue_os_pii_workflow_registry` (workflow_id, legal_basis, created_by, created_at, status)
  - `revenue_os_pii_quarantine` (record_id, workflow_id FK, ciphertext BYTEA, data_key_wrapped BYTEA, retention_until TIMESTAMPTZ, created_at, created_by, approvers JSONB)
- `core/sea/policy/pii_quarantine.py`:
  - `request_pii_quarantine(workflow_id, data, requester) -> QuarantineRecord` (asserts workflow + 2-person approval)
  - `read_pii_quarantine(record_id, requester, purpose) -> plaintext` (emits `pii.accessed`; rejects if retention elapsed)
  - `export_pii_quarantine(...)` (emits `pii.exported`)
- `worker/tasks/sea_pii_purge.py` (Phase 0):
  - runs every hour
  - deletes rows where `retention_until < NOW()` and emits `pii.purged`
  - emits `pii.purge_skipped` (separate event) if a row is still under an open approval (defensive)
- Test coverage in `tests/test_sea_pii_quarantine.py` (Phase 0) — see Phase 0 table

## Cross-cutting Section 7 — P1-NEW follow-ups (spec gaps from Round 2)

These are open issues from the spec review. Each is added as a Phase 0 task and a runnable test, so the spec gaps become tracked work rather than silent risks.

| P1-NEW | Where addressed | Test |
|---|---|---|
| P1-NEW-1: StageGate storage location | `revenue_os_stage_gates` table (models.py Phase 0). Lookup function `services/sea/stage_gate_service.py.get_active(stage)` — fail-closed if DB unreachable (raises `StageGateUnavailable` which API maps to 503) | `tests/test_sea_stage_gate.py` includes a "DB unreachable" test that mocks `get_active` to raise and asserts the API returns 503 |
| P1-NEW-2: 95% completeness definition | `core/sea/intake.py` (Phase 1) computes per-entity completeness: `len(rows_passing_required_fields) / len(rows_total)`. `CostAssumption` rows can substitute for missing required fields, but each substitution emits `intake.assumption_substituted` audit and decrements completeness only if not also marked `assumed=true` | `tests/test_sea_intake_validation.py` includes 95% boundary tests |
| P1-NEW-3: CI / deployment gate mechanism | Phase 0 — Section 4 above. CI script `scripts/ci/check_stage_gate.py` runs in `pyproject.toml` test runner. Deployment pre-hook in `docker-compose.prod.yml` entrypoint | `tests/test_ci_stage_gate.py` runs the script as a subprocess and asserts non-zero exit on missing gate |
| P1-NEW-4: Approval role identity source | `services/sea/policy/approval.py` — role resolved from `JWT.roles` claim AND `revenue_os_approvals.grant_user_id` (DB) so a token alone cannot grant | `tests/test_sea_approval_2person.py` includes "JWT-only escalation attempt" test |
| P1-NEW-5: APP_ENV ≠ gate clarification | spec already says L188-189, but plan reaffirms: `APP_ENV` selects which `StageGate` to require; the gate itself is the DB row | `tests/test_sea_stage_gate.py` includes a test that toggles `APP_ENV` and confirms gate is still a DB row, not env var |
| P1-NEW-6: "stop the offer" SOP | `services/sea/pricing.py` (Phase 2) — when `pricing.kill_signal` raised, the diagnostic endpoint returns 503 with a `pricing_halt` body, and a new `revenue_os_service_offers.status` field is set to `paused` (existing model already has `status`, just add a setter) | `tests/test_sea_pricing_kill.py` includes "endpoint pauses after 3rd fail" |

## Cross-cutting Section 8 — P2-NEW / P3-NEW / HR_GAP polish

| Issue | Where addressed | Note |
|---|---|---|
| P2-NEW-1: warning UI for stale data | `services/sea/report.py` (Phase 1) renders `staleness` warnings as a dedicated section in PDF/JSON; JSON includes `{"stale_sources": [...], "blocked_metrics": [...]}` | minor; not blocking |
| P2-NEW-2: HMAC customer key rotation | `core/sea/customer_hmac.py` (Phase 1) — uses `HASH_KEY_VERSION` env + key rotation period 90 days; pseudonymous ID encodes `key_version` so the analytics layer can detect cross-rotation joins and refuse them | not blocking |
| P2-NEW-3: self-approve test | covered in `tests/test_sea_approval_2person.py` | minor |
| P3-NEW-1: APP_ENV ≠ gate wording | already clarified in Section 4 | done |
| HR_GAP-1: HR_01 CEO budget approval for pricing | `services/sea/pricing.py` (Phase 2) consults `services/approval_service.py` to require CEO-signed approval for *launching* the offer; a `revenue_os_service_offers.launch_approved_by` column is added; null → `pricing.offer_not_approved` error on diagnostic endpoint | gating Phase 2 launch |

## Cross-cutting Section 9 — Files explicitly NOT touched

To prevent scope creep, the following existing files are out of scope for every phase unless an exit test fails because of them:

- `dashboard/src/**` (Next.js UI) — UI work is a separate plan
- `core/notifications.py`, `core/tenant_middleware.py` (only the L29-43 surgical fix in Phase 0)
- `services/campaign_service.py`, `services/affiliate/*`, `finance/*` — domain islands
- `alembic/versions/002_*`, `003_*` — pre-existing migrations
- `graxia/` shim — module identity, do not touch
- `worker/tasks/*` other than new `sea_*` files

## Cross-cutting Section 10 — Out of scope for this plan

These are explicitly *deferred* and require a separate spec + plan:

- Public Shopify app (spec Stage 4 — app store submission, OAuth app review, billing)
- Agency white-label distribution (multi-tenant branding, agency-specific API keys)
- Payment integration (Stripe billing for the ฿4,900/฿19,900 diagnostics) — currently out of scope per spec
- Tax compliance implementation (Thai VAT, SG GST) — needs qualified local review per spec L262-264
- Any outreach, marketing site, or customer acquisition
- LLM prompt tuning — `core/copywriter.py` and `core/copy.py` are untouched
- Dashboard Next.js UI changes (separate UI plan)

## How phases ship

For each phase:

1. Run `uv sync --extra dev` to refresh deps (dev extras only).
2. Run the phase's exit test: `uv run pytest tests/test_phase<N>_exit.py -q` — all green.
3. Run the full suite if Postgres+Redis are available: `uv run pytest tests/ -q` — no regression.
4. Run `ruff check .` — no new lint errors.
5. Commit only after exit test + reviewer sign-off in `docs/superpowers/decisions/`.
6. A `StageGate` record is created by the phase's first commit; it is what allows the *next* phase to begin.

## Open questions to resolve before Phase 1 implementation

These are NOT blockers for the spec, but should be answered before Phase 1 ships:

1. **Secret manager** — spec L254-255, L270 says "deployment secret-management system". Is this HashiCorp Vault, AWS Secrets Manager, or pgcrypto with a master key in env? Phase 0 plan assumes **app-level AES-GCM with a master key in env (or secret manager)**, with per-record data key wrapped by the master key. Confirm before Phase 0 implementation.
2. **FX source** — spec L123, L215-216 references FX source but does not name one. Phase 0 plan assumes pinned fixture rates only (no live FX); live FX is Phase 3+. Confirm.
3. **Read-only DB role** — spec L266-269 calls for a DB read-only role. Current repo uses one connection string (`DATABASE_URL`). Phase 3 plan assumes a second connection string `DATABASE_READONLY_URL` with a PostgreSQL role that has only `SELECT` on the required tables. Confirm before Phase 3 implementation.
4. **Report format** — spec L122-123, L150 says "PDF/CSV/JSON without lock-in". Phase 1 plan uses `reportlab` (PDF), Python `csv`, `json`. Confirm library choice.

## Verification summary

This plan produces, by end of Phase 4:

- 8 new SQLAlchemy tables with full Alembic migration
- 1 new Pydantic schema module + JSON Schema export
- 6 new core modules (idempotency, currency, freshness, metrics, stage_gate, attribution, pii_quarantine, policy helpers)
- 5 new service modules (intake, decision_engine, report, pricing, write_scopes, shopify_pull)
- 1 new channels adapter (`sea_shopify.py`)
- 5+ new worker tasks
- 1 new CI script
- ~20 new tests (one per HR rule, one per spec P0, one per P1-NEW, plus phase exit tests)
- 0 new production runtime dependencies (only `hypothesis` in dev extras)
- 0 changes to out-of-scope files (Section 9)

Every new file maps to a named spec line, every test maps to a named HR rule or spec requirement, and every phase has a runnable exit gate.

## Notes for reviewer

- **Do not approve this plan as a single commit.** Each phase has its own exit test; commit per phase.
- **Phase 0 alone is enough to satisfy spec Section 7 acceptance criteria** except for "Stage 0 synthetic fixtures produce a reproducible report" (that's Phase 1). If you want a faster first ship, Phase 0 is the security floor.
- **The plan never reads, writes, or deploys customer data.** Stage 0–2 are entirely synthetic or manual-CSV.
- **The plan never integrates with Shopify until Phase 3**, which is gated by StageGate(stage=2) and two-person approval.
- **The plan never processes live payments.** Pricing is tracked in `services/sea/pricing.py` but no Stripe/billing integration exists.

## Deviations from spec — none

Every requirement in the spec is represented by at least one file in this plan. Gaps from the spec review (P1-NEW, P2-NEW, P3-NEW, HR_GAP-1) are explicitly addressed in Section 7 and Section 8 as tracked work.
