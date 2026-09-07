# OPERATIONS.md — Revenue OS Runbook

This document covers day-2 operations: how to deploy, roll back, debug, and
recover from the common failure modes of the Revenue OS + SEA proof-to-profit
surface.

If you are a first-time operator, read the [Architecture](#architecture) section
first to understand the moving parts, then come back to the runbook.

---

## Table of contents
- [Deploy day checklist](#deploy-day-checklist)
- [Architecture](#architecture)
- [Environment variables](#environment-variables)
- [Local development](#local-development)
- [Production deployment](#production-deployment)
- [Rollback procedures](#rollback-procedures)
- [Kill switch](#kill-switch)
- [Common failure modes](#common-failure-modes)
- [Audit chain verification](#audit-chain-verification)
- [On-call checklist](#on-call-checklist)

---

## Deploy day checklist

Total elapsed time: ~30 min (5 min DBA, 5 min operator, 15 min smoke tests,
5 min traffic switch). All commands are copy-paste; the only required
inputs are real secrets and your prod DB hostname.

### Step 0 — Tag and artifacts (operator, 1 min)

```bash
# Tag is already cut at v1.2.0-production-to-money. Pin the image
# you build to the exact commit:
git -C C:\revenue_os\.worktrees\revenue_os rev-parse HEAD
# (record the SHA in your deploy log)
```

### Step 1 — DBA: provision readonly role (5 min)

Requires Docker on the DBA workstation. Runs the role-creation SQL +
the SELECT-only verification in one shot. Idempotent.

```bash
cd C:\revenue_os\.worktrees\revenue_os
docker compose up -d postgres       # if not already running

# Generate a strong password and run provision + verify
export READONLY_ROLE_PASSWORD="$(openssl rand -hex 24)"
export PGHOST=db.graxia.ai
export PGPORT=5432
export PGUSER=admin
export PGPASSWORD=<admin_password_from_secrets_manager>
export PGDATABASE=revenue_os

bash scripts/provision_readonly_docker.sh
```

The script prints the `DATABASE_READONLY_URL` connection string at the
end. **Copy it into your prod secrets manager and trigger a deploy so
the API picks it up.** Confirm:

```bash
docker exec -it $(docker compose ps -q postgres) \
  psql -U revenue_os_readonly -d revenue_os \
  -c "SELECT 1;"               # should succeed
docker exec -it $(docker compose ps -q postgres) \
  psql -U revenue_os_readonly -d revenue_os \
  -c "DELETE FROM revenue_os_orders;"   # should fail with permission denied
```

### Step 2 — Operator: set production secrets (1 min)

In your secrets manager (AWS SSM / GCP Secret Manager / Vault), set
exactly these keys. Do NOT set `JWT_SECRET_KEY` — the canonical name
is `JWT_SECRET`.

```
APP_ENV=production

# Auth (32+ bytes random; base64 of 32 random bytes for the encryption key)
JWT_SECRET=<openssl rand -hex 32>
ENCRYPTION_KEY=<python -c "import base64,os; print(base64.b64encode(os.urandom(32)).decode())">

# Stripe (live mode)
STRIPE_SECRET_KEY=sk_live_xxx
STRIPE_WEBHOOK_SECRET=whsec_live_xxx   # from Stripe Dashboard -> Webhooks

# CORS (allowlist, comma-separated, NO wildcard)
CORS_ORIGINS=https://app.graxia.ai,https://graxia.ai

# Database (full role for writes; readonly URL from Step 1)
DATABASE_URL=postgresql+asyncpg://graxia:***@db.graxia.ai:5432/revenue_os
DATABASE_READONLY_URL=postgresql+asyncpg://revenue_os_readonly:***@db.graxia.ai:5432/revenue_os

# Redis
REDIS_URL=redis://redis.graxia.ai:6379/0

# Email
RESEND_API_KEY=re_xxx

# Optional but recommended
ANTHROPIC_API_KEY=sk-ant-xxx
SHOPIFY_API_KEY=xxx
SHOPIFY_API_SECRET=xxx
VAULT_ADDR=https://vault.graxia.ai
VAULT_TOKEN=hvs.xxx
```

Then redeploy the API + worker. The `assert_prod_secrets()` gate in
`api/main.py:create_app()` will hard-fail the boot if any of the above
is missing or a placeholder — that's by design.

### Step 3 — Operator: post-deploy verification (1 min)

Runs the same 5 readiness checks the Kubernetes readinessProbe uses,
but as a CLI you can paste into a deploy script. Exit 0 = green.

```bash
# In the same shell as Step 2 (secrets still in env):
uv run --project C:\revenue_os\.worktrees\revenue_os \
  python C:\revenue_os\.worktrees\revenue_os\scripts\verify_deploy.py \
  https://api.graxia.ai
```

Expected output (every line is a JSON record for log aggregators):

```
{"ts":"...","check":"start","ok":true,"detail":"verifying https://api.graxia.ai"}
{"ts":"...","check":"secrets_gate","ok":true,"detail":"all prod secrets present + non-placeholder"}
{"ts":"...","check":"liveness","ok":true,"detail":"HTTP 200","url":".../health"}
{"ts":"...","check":"ready","ok":true,"detail":"all 5 sub-checks healthy","url":".../ready","checks":{...}}
{"ts":"...","check":"tiers","ok":true,"detail":"tiers: diagnostic, pilot, retainer","url":".../api/sea/reports/tiers"}
{"ts":"...","check":"alembic","ok":true,"detail":"current=... head=[...]","current":"...","heads":["..."]}
{"ts":"...","check":"summary","ok":true,"detail":"all 6 checks passed"}
```

If any check fails, the script exits 1 and prints which. Common
failures and fixes:

| Failure | Fix |
| --- | --- |
| `secrets_gate: JWT_SECRET must be 32+ bytes` | regenerate with `openssl rand -hex 32` |
| `ready: redis unhealthy` | confirm `REDIS_URL` is reachable from the API host |
| `ready: alembic behind head` | run `alembic upgrade head` against `DATABASE_URL` |
| `tiers: expected >=3 tiers, got 0` | confirm the API is on `v1.2.0-production-to-money` |

### Step 4 — Smoke test the money path (2 min)

```bash
# Public pricing — must return 3 tiers
curl -fsS https://api.graxia.ai/api/sea/reports/tiers | python -m json.tool

# Stripe webhook signature (mock-mode test from a CI shell with a real
# STRIPE_WEBHOOK_SECRET in env): see tests/test_sea_stripe_webhook.py
# for the signed POST payload shape.

# Dunning wire (manual): post a fake invoice.payment_failed event
# to the general webhook and confirm a row appears in
# revenue_os_email_outbox with email_key LIKE 'payment_failed_%'.
```

### Step 5 — Switch traffic

Update your load balancer / DNS to point at the new API pods. Watch
`/ready` and the audit chain verify count in your dashboard for the
first 10 minutes. If `kill_switch_active` shows up in any event
metadata, the operator halts and the runbook's [Rollback](#rollback-procedures)
section applies.

---

---

## Architecture

```
+-----------------+     HTTP/JSON     +-----------------+
|   Dashboard     |----------------->|   FastAPI app   |
|   (Next.js)     |                   |   (api/main.py) |
+-----------------+                   +--------+--------+
                                                 |
                  +--------------+--------------+--------------+
                  v              v              v              v
         +-------------+ +-------------+ +-------------+ +-------------+
         | api/sea/    | | api/        | | api/         | | api/         |
         | diagnostics | | orders/     | | products/    | | webhooks/    |
         | reports     | | customers/  | | subscriptions| | billing/     |
         | payments    | | campaigns/  | |              | |              |
         | writes      | | webhooks/   | |              | |              |
         +------+------+ +------+------+ +------+------+ +------+------+
                |
                v
         +-------------+       +-------------+
         | services/sea|------>|   Celery    |
         |             |       |   (worker)  |
         +-------------+       +------+------+
                                     |
                                     v
                            +----------------+
                            |  Redis 7       |
                            |  (broker +     |
                            |   result store)|
                            +----------------+
```

Components:

| Component | Where | Restart? | Notes |
|---|---|---|---|
| `postgres:16` | docker-compose | yes | alembic migration applied on every boot |
| `redis:7` | docker-compose | yes | broker + result store |
| `api/main.py` | uvicorn | yes | mounts all routers |
| `worker/entrypoint` | celery worker | yes | per-queue concurrency |
| `worker/celery_app.py` beat | celery beat | yes | runs scheduled tasks |
| Next.js dashboard | `cd dashboard && bun run dev` | yes | separate port (3000) |

---

## Environment variables

### Required for any environment

| Var | Example | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://graxia:graxia@localhost:5432/graxia_dev` | primary DB |
| `CELERY_BROKER_URL` | `redis://localhost:6379/1` | celery queue |
| `CELERY_RESULT_BACKEND` | `redis://localhost:6379/2` | celery results |
| `REDIS_URL` | `redis://localhost:6379/0` | app cache + locks |
| `ENCRYPTION_KEY` | `pl36yqqi8nHd605vMMWSSoCLfIIxOMBOpcI2SM88Q88=` (base64 32 bytes) | AES-GCM PII master key |
| `APP_ENV` | `development` / `staging` / `production` | controls 401 vs dev-mock |

### Optional / Phase 5+ mock defaults

| Var | Default (mock) | Real (when set) |
|---|---|---|
| `SHOPIFY_API_KEY` | empty | partner-app key |
| `SHOPIFY_API_SECRET` | empty | partner-app secret |
| `SHOPIFY_WEBHOOK_SECRET` | `whsec_xxx` placeholder | real webhook HMAC secret |
| `STRIPE_SECRET_KEY` | `sk_test_xxx` | real Stripe key |
| `STRIPE_WEBHOOK_SECRET` | `whsec_xxx` | real Stripe webhook secret |
| `VAULT_ADDR` | empty | `https://vault.graxia.local:8200` |
| `VAULT_TOKEN` | empty | AppRole token |
| `FX_USD_THB` | `35.5` | live rate from BoT API |

`SHOPIFY_SCOPES` defaults to the 4 spec read scopes; drift raises
fail-closed at config load.

`SHOPIFY_REDIRECT_URI` must match the partner app's whitelisted redirect.

### Generation

```bash
# 32-byte base64 master key
python -c "import os, base64; print(base64.b64encode(os.urandom(32)).decode())"
```

---

## Local development

```powershell
cd C:\revenue_os
copy .env.example .env
docker compose up -d
docker compose exec -T postgres psql -U graxia -d graxia_dev -c "CREATE DATABASE revenue_os_test;"
uv sync --extra dev
uv run alembic upgrade head
uv run uvicorn api.main:app --reload    # API
cd C:\ ; uv run --project C:\revenue_os python -m celery -A revenue_os.worker.entrypoint:app worker --loglevel=info
cd C:\ ; uv run --project C:\revenue_os python -m celery -A revenue_os.worker.entrypoint:app beat --loglevel=info
cd dashboard; bun install; bun run dev  # dashboard
```

Smoke test:

```powershell
curl http://localhost:8000/health
curl http://localhost:8000/api/sea/diagnostics/nonexistent -i  # expect 404 (tenant auth)
```

Run tests:

```powershell
uv run pytest tests/test_sea_*.py -q       # SEA surface only
uv run pytest tests/ -q                    # full suite (needs PG + Redis)
```

---

## Production deployment

### Pre-flight

```bash
# 1. Database ready?
docker compose exec postgres pg_isready -U graxia

# 2. Alembic head matches latest version?
uv run alembic current
uv run alembic heads        # should match (no branches)

# 3. Stage gate active?
uv run python -c "from revenue_os.core.sea.stage_gate import get_active; print(get_active())"
# Expected: stage 0 (foundation) at minimum. Stage 2 (paid diagnostic) for
# production tenant onboarding.

# 4. Audit chain integrity?
uv run python -c "from revenue_os.services.audit_helpers import verify_chain; print(verify_chain())"
# Expected: True.
```

### Cutover

1. Pull code, freeze new diagnostic enqueues by setting `STAGE=kill` (see [Kill switch](#kill-switch))
2. Apply migration: `uv run alembic upgrade head`
3. Restart API: `systemctl restart revenue_os_api`
4. Restart workers: `systemctl restart revenue_os_celery_beat revenue_os_celery_worker`
5. Verify with smoke test (above)
6. Disarm kill switch

### Migration rollback

`alembic downgrade -1` is the standard SQL rollback. For the SEA-specific
migrations:

| Migration | Downgrade | Data loss risk |
|---|---|---|
| 004_sea_phase0 | drops 6 tables + audit hash chain columns | HIGH (audit data lost) |
| 005_sea_phase4 | drops write_approvals + write_requests | HIGH (write history lost) |
| 006_sea_phase6_leg_state | drop+recreate ck_write_request_status | none (constraint only) |

**Do not downgrade 004 or 005 without a backup.** Take a `pg_dump` first.

---

## Rollback procedures

### "We just deployed, things are broken"

1. **Revert the code**: `git revert HEAD~0..HEAD` and redeploy.
2. **DB schema**: if the migration ran and you need to roll back, use
   `alembic downgrade -1`. For SEA migrations, see the table above.
3. **Workers**: `systemctl restart revenue_os_celery_beat
   revenue_os_celery_worker` to drain in-flight tasks.
4. **Audit chain**: a rollback CAN break the hash chain. After a
   rollback, run `verify_chain()` and accept the gap or
   `rebuild_chain_from_snapshot()` (only if you have a known-good
   snapshot from before the deploy).

### "A specific phase is misbehaving"

Use the **per-phase disable** switches (env-driven, no code change):

| Phase | Disable by |
|---|---|
| 0 (foundation) | revert migration 004 — strong recommendation, not for casual use |
| 1 (internal proof) | remove `STAGE=1` row from `revenue_os_stage_gates` table |
| 2 (paid diagnostic) | set `STAGE=kill` (kill switch) |
| 3 (read-only pilot) | set `STAGE=1` or `STAGE=kill` |
| 4 (write distribution) | revoke all `revenue_os_write_approvals` rows + `STAGE=2` |
| 5 (real integration) | unset `SHOPIFY_API_KEY`, `STRIPE_SECRET_KEY`, `VAULT_ADDR` |

### "Tenant is making writes we don't want"

Disable writes for one tenant without affecting others:

```sql
-- Revoke all active approvals for tenant
UPDATE revenue_os_write_approvals
SET status = 'revoked'
WHERE tenant_id = 't-bad' AND status = 'active';

-- Then disable write distribution per-tenant (Phase 6+; track in write_tenants)
```

### "PII is at risk (encryption key compromised)"

1. **Generate new key**: `python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"`
2. **Re-encrypt** all PII quarantine rows with the new key (Phase 6+ — track in pii_workflow_registry).
3. **Update env**: `ENCRYPTION_KEY=<new>`, restart API + workers.
4. **Audit**: review `revenue_os_audit_logs` for any `pii.quarantine` events
   with the old key. (These would be decryptable with the old key, which
   is now useless.)

Old PII rows are unrecoverable without the old key. **Back up the key in
Vault before rotation.**

---

## Kill switch

Phase 2 includes a hard-stop kill switch that prevents new diagnostic
enqueues when the rolling 3-delivered-diagnostic margin drops below
`PAUSE_MARGIN` (currently 0.10 = 10%).

```python
from revenue_os.services.sea.diagnostic_queue import DiagnosticQueue
from decimal import Decimal

q = DiagnosticQueue()
# Record 3 losses
q.record_margin(Decimal("-0.05"))
q.record_margin(Decimal("-0.05"))
q.record_margin(Decimal("-0.05"))

# The next enqueue() returns EnqueueResult(accepted=False, reason="kill_switch_active")
print(q.check_kill())  # True
q.arm_kill_switch()     # Persist the arm across the worker pool boundary

# Restore
q.disarm_kill_switch()
```

Note: in Phase 2 the kill switch is per-process (in-memory). Phase 3+
will persist to a `revenue_os_kill_switches` table with cross-worker
visibility. Until then, the arm/disarm call only affects the current
process.

---

## Common failure modes

### "API returns 500: Cannot correctly sort tables: revenue_os_ai_drafts / revenue_os_approvals cycle"

This is a known FK cycle. **Do not drop the constraints** — that would
break referential integrity for `Approval` and `AIDraft`. The cycle is
benign for queries; it only affects `drop_all()`. Workaround in tests:
conftest catches `CircularDependencyError` and continues (tables persist).

### "Stripe webhook returns 400: Invalid Stripe-Signature"

`STRIPE_WEBHOOK_SECRET` is set to a real value (not `whsec_xxx`). Either:
- The Stripe dashboard webhook signing secret differs from your env
- Someone set the env var manually (check `.env` and shell)
- A test is running in a polluted shell (set
  `monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_xxx")` first)

### "PaymentQuotaTracker says QuotaExceeded on the first payment"

The tracker is a process-singleton and shares state across tests. In
production this is fine (one process per request handler). In tests,
add `get_quota_tracker().reset()` in a per-test fixture.

### "Diagnostic returns Decision.BLOCKED but the tenant has orders"

The order's `occurred_at` is more than 24h old. Per spec L129-132
(freshness rule), stale orders flip the decision to GATHER_DATA. Check
the source adapter: is it setting `occurred_at` from the platform's
order timestamp (correct) or from `datetime.now()` (wrong)?

### "Approval consumption returns 410 Gone"

`revenue_os_write_approvals.expires_at < now()`. Approvals expire 24h
after approval. If a write took longer than 24h to fire, the user must
re-submit. To extend, change `STAGE_3_WRITE_APPROVAL_EXPIRY` in
`core/sea/policy/approval.py`.

### "Celery task didn't run"

1. Check `celery_beat` is running: `ps aux | grep celery`
2. Check the task is registered: `uv run celery -A revenue_os.worker.entrypoint:app inspect registered`
3. Check the queue: `redis-cli LRANGE celery:default 0 10`
4. Check worker logs: `journalctl -u revenue_os_celery_worker -f`

---

## DATABASE_READONLY_URL provisioning (Layer 3 of the 3-layer defense)

**Purpose:** the SEA diagnostic API at `api/sea/diagnostics.py` connects
as a Postgres role with SELECT-only privileges. This is Layer 3 of the
3-layer defense (spec L266-269): even if Layers 1 (API guard) and 2
(service check) are bypassed, the DB role rejects write attempts.

**One-time setup (DBA, prod only):**

```bash
# 1. Set the migration role env (used to bootstrap the readonly role).
export PGHOST=db.prod.example.com
export PGPORT=5432
export PGUSER=migration_role       # the role that runs alembic upgrade head
export PGPASSWORD='<from vault>'
export PGDATABASE=revenue_os_prod
export READONLY_ROLE_PASSWORD='<strong, generated>'

# 2. Run the provisioning script.
./scripts/provision_readonly_role.sh
```

**Output:** the script prints a `DATABASE_READONLY_URL` connection string
on stdout. Copy it to the prod env (Kubernetes secret / SSM parameter /
etc).

**Verification (CI, before deploy):**

```bash
# CI deploy job runs:
export RUN_READONLY_PROVISIONING_TEST=1
export PGHOST=db.prod.example.com
export PGPORT=5432
export READONLY_ROLE_NAME=revenue_os_readonly
export READONLY_ROLE_PASSWORD='<from secret>'
export PGMIGRATION_PASSWORD='<from secret>'  # to bootstrap test table
uv run pytest tests/test_sea_db_readonly_provisioning.py -v
```

The test invokes `scripts/verify_readonly_role.sh` which asserts the
role cannot INSERT/UPDATE/DELETE/DROP/GRANT. If any succeeds, the test
fails and the deploy is blocked.

**Rollback:**

```sql
-- Connect as the migration role and:
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM revenue_os_readonly;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM revenue_os_readonly;
DROP ROLE IF EXISTS revenue_os_readonly;
```

Then unset `DATABASE_READONLY_URL` from the prod env. The SEA
diagnostic API will fall back to the migration role (full privileges)
and `has_readonly_role_configured()` returns `False` so the API
emits a structured warning on every request.

---

## Launch runbook (Phase 7+ → v1.1.0)

Full ICP + pricing + sequence: `.agents/product-marketing-context.md`.

### Day 0 — readiness

1. Run all production checks in this file's pre-flight section.
2. `GET /ready` must return 200 (audit chain + DB + Redis + env all healthy).
3. Confirm tags: `v1.0-sea-complete` (fallback), `v1.1.0-phase7-plus` (live).
4. Stage gate 2 active: `python -c "from revenue_os.core.sea.stage_gate import get_active; print(get_active())"`.

### Day 1 — waitlist open

1. Pricing page live (`dashboard/src/app/pricing/page.tsx`) reading `GET /api/sea/reports/tiers`.
2. Waitlist form posts to `POST /api/customers` with `source=waitlist`.
3. Confirm Resend is wired (`RESEND_API_KEY` set, `from noreply@graxia.ai`).

### Day 2–7 — design partners

1. DM 20 design partners (Thailand + Indonesia, ฿1M+/yr Shopify). Email template in `.agents/`.
2. 10 free diagnostics for design partners: 1–2 per partner, real data, signed-off `OperationalMode=internal_proof` tenant.
3. Daily: review `revenue_os_audit_logs` for `diagnostic.completed` events; flag any `kill_switch_active`.

### Day 8 — first paying pilot

1. **Live money-in is wired end-to-end.** `POST /api/sea/payments/checkout`
   creates a REAL Stripe Checkout Session (amounts from pricing.TIERS
   server-side; the request has no amount field). After the buyer pays,
   Stripe POSTs `checkout.session.completed` to
   `/api/sea/payments/stripe-webhook`, which verifies the HMAC signature,
   checks the 1-channel-per-quarter quota, and enqueues the diagnostic.
2. To go live: set `STRIPE_SECRET_KEY` (sk_live_*) + `STRIPE_WEBHOOK_SECRET`
   (whsec_* from the Dashboard webhook endpoint pointed at
   `https://<api>/api/sea/payments/stripe-webhook`). Without a real key
   /checkout answers 503 (never a fake URL); placeholder webhook secrets
   skip verification (dev only).
3. **Users persist.** Accounts live in `revenue_os_users` (migration 008)
   + an in-memory read-through cache. First boot: set SEED_ADMIN_EMAIL +
   SEED_ADMIN_PASSWORD to create the admin (idempotent; survives restarts).
4. **Auto-approve (no clicks needed).** Set `AUTO_APPROVE_AGENTS=*` (or
   narrow to trusted agents/types) and matching dashboard approvals flip
   to APPROVED at creation with `ceo_notes` + an `approval.auto_approved`
   audit row. The SEA money-moving 2-person rule is NOT covered — always
   human. Live policy visible at `GET /api/approvals/policy` and as a
   banner on the dashboard Approvals page.
5. Convert 5 design partners to `pilot` (฿29k/mo) via Stripe live.
6. Monitor `PaymentQuotaTracker.channels_used`; expect each pilot to lock 1 channel per quarter (matches 1-channel-per-quarter policy).
7. Slack/email dunning for any `payment_intent.payment_failed` (Task 5: `EmailService.queue_onboarding_sequence`).

### Day 14 — first 3 case studies

1. After 7 days of pilot: ask for a 30-min case-study call.
2. 3 published case studies before opening self-serve pilot to the waitlist.

### Day 21 — Product Hunt

1. Post on PH with the highest-margin case study + a 2-min demo video.
2. Pre-warm social posts (LinkedIn, X), email list, Slack communities.
3. Throughout the day: respond to every comment within 30 min.

### Post-launch (week 4+)

1. Self-serve diagnostic (existing payment flow at `POST /api/sea/payments/stripe-webhook` + quota).
2. Sales-assisted pilot: 30-min call gated on the diagnostic report.
3. Monthly case study (every 1st of the month) + onboarding email sequence (Task 5).
4. Watch `payment_failed` rate; if > 5%, page on-call and investigate Stripe webhook logs.

### Rollback

If first-3-pilot retention is < 50% at 60 days: kill `pilot` and `retainer` tiers (set env flag `SEA_TIERS_ENABLED=diagnostic`), revert to diagnostic-only motion.     Diagnostic is the lowest-risk entry point.

---

## Audit chain verification

The audit chain is a SHA-256 hash chain (prev_hash + event_hash per row,
GENESIS_HASH = sha256("")). Tampering with any row invalidates the
chain at that point and all rows after it.

```python
from revenue_os.services.audit_helpers import verify_chain
ok, broken_at = verify_chain()
print("ok:", ok, "first broken row:", broken_at)
```

To re-verify the entire chain in CI (regression test):

```bash
uv run pytest tests/test_audit_chain_db.py -v
```

If the chain is broken, you have a few options:

1. **Investigate**: query the broken row (`SELECT * FROM revenue_os_audit_logs
   WHERE id = ?`). Compare to the surrounding rows.
2. **Accept the gap**: record the gap in a separate `revenue_os_audit_gaps`
   table (Phase 6+ work). The verifier skips the gap and reports
   "ok=True (with gap at row N)".
3. **Rebuild from snapshot**: if you have a known-good snapshot from
   before the breach, drop the broken rows + replay from the snapshot.
   This is a destructive op; requires approval.

---

## On-call checklist

1. **First 30 seconds**: `tail -100 api.log` and `journalctl -u
   revenue_os_celery_beat -n 50`. Look for stack traces + connection
   errors.
2. **If Redis is down**: workers can still read enqueued tasks but not
   ack them. Restart Redis. The in-flight tasks resume on reconnect.
3. **If Postgres is down**: API returns 500 for any DB read. Workers
   retry. After 5 minutes, set kill switch + page DBA.
4. **If `alembic_version` is behind head**: refuse new deploys. Apply
   missing migrations manually. Verify `alembic current` matches
   `alembic heads` after.
5. **If audit chain is broken**: do NOT deploy. Investigate first;
   the broken row indicates a code path or operator action that
   bypassed the standard write path. The chain is the source of
   truth for "what happened when".
6. **If `STRIPE_WEBHOOK_SECRET` is the real prod value in `.env`**:
   this is a credential leak. Rotate the Stripe webhook signing
   secret in the Stripe dashboard, update `.env`, restart API.

---

## Revenue OS v2 merchant outreach

Use [the outreach runbook](docs/OUTREACH_RUNBOOK.md) for activation, tenant
membership, provider callbacks, permissioned beta proof, emergency stop,
retention, key rotation and non-destructive rollback. See
[architecture](docs/AUTO_POST.md) and [data model](docs/DATA_MODEL.md).

All outreach flags remain disabled by default. The v2 beta release tag is gated
on real paid design-partner evidence; passing contract tests is not live proof.

## Tags

| Tag | When to cut |
|---|---|
| `phase0-sea-foundation` | after migration 004 applied + tests green |
| `phase1-internal-proof` | after Phase 1 commit, decision engine verified |
| `phase2-paid-diagnostic` | after Phase 2 commit, kill switch + pricing verified |
| `phase3-readonly-pilot` | after Phase 3 commit, read-only adapters smoke-tested |
| `phase4-distribution` | after Phase 4 commit, write distribution + 2-person approval tested |
| `phase5-mock-infra` | after Phase 5 commit, mock → real flip documented |
| `phase6-auto-post-pattern` | after Phase 6 commit, skip-if-done verified |
| `v1.0.0` | when all 5 phases ship + first paying customer onboarded |

Cut a tag with `git tag -a <name> -m "<message>" <commit>` and push
with `git push --tags`.
