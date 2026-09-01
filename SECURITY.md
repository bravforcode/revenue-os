# SECURITY.md — Revenue OS Threat Model

This document describes the threat model, security guarantees, and known
limitations of the Revenue OS + SEA proof-to-profit surface.

**TL;DR**: 5 layers of read-only enforcement, AES-GCM PII encryption with
Vault migration path, 2-person approval for writes, full audit chain with
SHA-256 tamper detection, scoped Shopify read-only OAuth.

---

## What we defend against

| Threat | Defense |
|---|---|
| Tenant reads another tenant's data | `tenant_id` on every row + `core/tenant_middleware.py` JWT resolution + per-route tenant scoping in `api/sea/auth.py:get_sea_tenant` |
| Operator reads PII at rest | AES-GCM with HKDF per-record keys (HR_10 + spec L229-239); `services/sea/secrets.py:SecretsBackend` abstraction; Vault migration path |
| Tenant triggers an unwanted write | 2-person approval: `revenue_os_write_approvals` row with `requester + approver_1 + approver_2` (no self-approve, no same-approver); `services/sea/write_approvals.py:consume_approval_for_tenant` re-validates role pair at consume time |
| Tenant exceeds their subscription quota | `services/sea/payment_quota.py` enforces 1-channel-per-quarter per tenant; idempotent on retry (same session_id) |
| Shopify store granted extra scopes | `services/sea/shopify_oauth.py:assert_token_unchanged_scopes` blocks scope drift at token exchange time |
| Audit log tampering | SHA-256 hash chain: each row's `event_hash` = SHA-256(`prev_hash || canonical`); `verify_chain()` detects a 1-bit flip at any point |
| PII leak via DiagnosticQueue | PII quarantine (`revenue_os_pii_quarantine`) — fields are AES-GCM encrypted before insert; `services/sea/pii_quarantine_service.py:read_quarantine` decrypts only on a `lease_ttl_seconds`-bounded lease |
| Untrusted external data (webhook payload) | HMAC verification for all webhooks: Shopify `X-Shopify-Hmac-Sha256`, Stripe `Stripe-Signature`, AWS `X-Amz-Signature`; verified at API entry point before any handler runs |
| Stale data misleading a decision | `core/sea/freshness.py:check` flags any source >24h old; `decision_engine.py` returns GATHER_DATA (not GO) with `stale_source:NAME:AGEh` warnings |
| Operator silently disables a phase | `revenue_os_stage_gates` row + `scripts/check_stage_gates.py` is run in CI/manual; missing or expired gate raises 503 |

---

## What we do NOT defend against (deferred or out of scope)

| Threat | Why | Workaround |
|---|---|---|
| Database compromise (operator with read access to disk) | We can't encrypt PII in Postgres JSONB columns without breaking the index model | Vault migration (Phase 5+) will encrypt at the application layer with a stronger KDF; the column-level rotation is on the roadmap |
| Compromised host shell environment | An attacker with shell access can set `STRIPE_WEBHOOK_SECRET=whsec_xxx` to bypass mock mode and read real Stripe traffic | Network-level controls (VPC, mTLS); env var signing (Hashicorp Vault Agent) on the roadmap |
| Supply chain attack on `pypi` packages | We don't pin hashes; `uv pip install` does signature check by default but not reproducible builds | `uv pip install --require-hashes` (Phase 6+) + private pypi mirror |
| Denial of service via expensive LLM calls | The Anthropic client is a direct dependency with no rate limit / circuit breaker | Layer 7 load balancer + per-tenant rate limit (Phase 6+); see `core/rate_budget.py` |
| Compromised dashboard XSS | We use Next.js which has built-in XSS protection, but `dangerouslySetInnerHTML` is not used | Trust the framework; review any future PR that adds raw HTML |
| Tenant DDoS via repeated webhook replay | Stripe retries are auto-ack'd; Shopify retries are auto-ack'd; but a determined attacker could send 10k+ webhooks to our endpoint | Cloudflare rate limit + idempotency key check (`revenue_os_oauth_clients` table); rate limit per `stripe_session_id` |
| Insider exfiltrating audit log | The audit chain is in Postgres; an operator with `SELECT` access can read the chain | Encryption at rest (RDS), column-level encryption for the most sensitive event types; Phase 6+ work |

---

## Cryptographic primitives

| Purpose | Algorithm | Where |
|---|---|---|
| PII at rest | AES-256-GCM with 12-byte nonce (random per record) | `services/sea/pii_quarantine_service.py:_encrypt_payload` |
| Per-record key | HKDF-SHA-256(master, info=tenant_id) | `services/sea/pii_quarantine_service.py:_derive_record_key` |
| Audit chain | SHA-256 hash chain (prev_hash || canonical_bytes) | `core/sea/audit_chain.py:compute_event_hash` |
| Token signing | HS256 (JWT) for short-lived access | `services/auth_service.py:sign_token` |
| API key hashing | bcrypt (cost=12) | `services/apikey_service.py:hash_key` |
| Webhook signature | HMAC-SHA-256 (Shopify, Stripe) | `api/sea/payments.py:verify_stripe_signature`, `services/sea/shopify_oauth.py:verify_webhook_hmac` |

All algorithms are constant-time where the standard library provides
it (`hmac.compare_digest`). We do not hand-roll crypto.

### Master key

`ENCRYPTION_KEY` is a 32-byte base64 string. It lives in:
- Local: `.env` (gitignored, never committed)
- Production: Vault KV `secret/data/graxia/sea/master` (Phase 5+)
- The env var is read on app startup and cached in
  `services/sea/secrets.py:_BACKEND`. **Never log it.**

If `ENCRYPTION_KEY` is unset or wrong-length, the app refuses to
start (fail-closed).

---

## Authentication

| Surface | Mechanism |
|---|---|
| Dashboard → API | JWT in `Authorization: Bearer <token>`, HS256, 1h expiry |
| API → Stripe | `sk_test_*` / `sk_live_*` in `STRIPE_SECRET_KEY` |
| API → Shopify | OAuth 2.0 with offline access; 4 read scopes pinned |
| API → Vault | AppRole token, rotated every 24h (Phase 5+) |
| Service-to-service (Celery) | Redis ACL (Phase 6+); currently `AUTH=""` in dev |

`api/deps.py:get_current_user` validates the JWT and resolves the
user. `api/sea/auth.py:get_sea_tenant` is the SEA-specific dependency
that adds tenant resolution. Production = 401 when no token.

In dev (`APP_ENV=development`), the absence of a token falls back to
the dev-mock tenant `t-internal-proof`. Set `SEA_MOCK_TENANT_DISABLED=1`
to force production-style 401s in dev.

---

## Authorization

Three layers, per spec L266-269:

### Layer 1 — API route

`api/sea/writes.py` calls `assert_writable(action)` (from
`services/sea/write_scopes.py`) before any write. Blocked → 503.

`api/sea/diagnostics.py` calls `require_stage_gate_2()` (when the
gate service is available; otherwise 503). The gate is sourced from
`revenue_os_stage_gates` table with a 24h expiry.

### Layer 2 — Service

`services/sea/write_scopes.py:assert_writable` is called from the
service entry point as a defense in depth. The internal API may
forget to call it, but the service won't.

### Layer 3 — Database

Currently **not implemented** (deferred). The plan: a
`revenue_os_readonly` Postgres role with `SELECT` only on the
diagnostic tables. The diagnostic API connects as readonly; the
write API connects as the full role. The readonly role's connection
string lives in `DATABASE_READONLY_URL`.

When Layer 3 is in place, even a complete Layer 1+2 bypass cannot
write to a diagnostic table.

---

## Tenant isolation

Every SEA table has a `tenant_id String(64) NOT NULL` column with an
index. Every query in the SEA surface filters by `tenant_id`. The
tenant is resolved from the JWT (not the request body) and is
immutable for the lifetime of the request.

Cross-tenant access returns **404** (not 403) to prevent tenant
oracle attacks (per Phase 4 bug fix). The `consume_approval_for_tenant`
function does the tenant check + lock in a single `SELECT ... FOR
UPDATE` query — see Bug #3 fix in CHANGELOG.md.

---

## Write distribution

All writes are gated by a 2-person approval nonce:

```
write.requested  -> approval row created (status=active, expires=+24h)
write.approved   -> nothing (the approval is the approval)
write.rejected   -> approval row updated (status=rejected)
write.executed   -> WriteRequest row created, request to platform fires
```

The approval row requires:
- `requester` (the person asking)
- `approver_1` (first signer)
- `approver_2` (second signer)

Invariants:
- `requester != approver_1` and `requester != approver_2`
  (no self-approval)
- `approver_1 != approver_2` (two distinct people)
- `approver_1, approver_2 in STAGE_3_APPROVER_ROLES`
  (`tenant_owner` + `graxia_operator` per spec L275-278)
- Approval expires 24h after `approved_at`
- One-time use: `consume_approval_for_tenant` flips `status=consumed`

Consumption is **atomic**: a `SELECT ... FOR UPDATE WHERE
approval_id=? AND tenant_id=?` ensures that two parallel consumers
cannot both succeed. The second one sees `status=consumed` and
raises `ApprovalConsumed`.

The `consume_approval_for_tenant` function ALSO re-validates the
role pair at consume time (defense in depth — see Phase 5
hardening). A row inserted by a future direct DB write without
the role pair check cannot be consumed.

---

## Audit chain

Every state-changing event is recorded in `revenue_os_audit_logs`
with:
- `id` (UUID)
- `event_type` (one of 28 string constants in
  `core/sea/audit_chain.py:ALL_EVENTS`)
- `metadata` (JSONB)
- `prev_hash` (SHA-256 hex of the previous row's canonical bytes)
- `event_hash` (SHA-256 hex of `prev_hash || this row's canonical bytes`)

The chain is verifiable:

```python
from revenue_os.services.audit_helpers import verify_chain
ok, broken_at = verify_chain()
```

A 1-bit flip in any `metadata` field or any `event_hash` breaks
the chain at that point and all rows after it. We test this in
`tests/test_sea_resilience.py` with a known tamper.

**Note**: a verified chain proves "no operator has altered the
chain since these rows were written" — but it does NOT prove
"the underlying business logic was correct". The chain is one
of two halves of an audit story; the other half is application
correctness (covered by unit + integration tests).

---

## PII handling

Per spec L229-239 and HR_10:

- PII fields in the diagnostic intake (customer email, customer
  name, address) are encrypted before being stored.
- The encryption uses a per-record key derived via HKDF from the
  master key + `tenant_id`. This means a leaked `tenant_id`'s
  records cannot decrypt records of another `tenant_id`, even
  with the same master key.
- Plaintext PII only exists in transit: the API request body,
  the LLM call (if any), the report.
- The report includes a `fingerprint` (SHA-256 of the canonical
  intake) so the tenant can verify the report came from their
  exact input.
- PII is purged from `revenue_os_pii_quarantine` after 30 days
  via the `sea_pii_purge` Celery task (scheduled daily at
  03:07 UTC).

---

## Reporting vulnerabilities

We do not currently run a public bug bounty. Internal disclosures:

- Email: `security@graxia.local` (placeholder — replace with the real address when launched)
- SLA: triage within 5 business days, fix within 30 days for HIGH severity.

Severity classification (CVSS v3.1-inspired):

| Severity | Response time | Examples |
|---|---|---|
| CRITICAL | 24h | Remote unauthenticated RCE, full DB read |
| HIGH | 7d | Cross-tenant data access, bypass of 2-person approval |
| MEDIUM | 30d | Information disclosure (timing attack, version leak) |
| LOW | 90d | Best-practice violations, missing security headers |

Please include in your report:
1. Reproduction steps
2. The phase affected (0-6)
3. The endpoint or table involved
4. The expected vs actual behavior
5. Your assessment of the impact

---

## Scope (what's IN the bounty)

| In scope | Out of scope |
|---|---|
| `api/sea/*` (Phase 3-5) | `dashboard/*` XSS that requires user interaction |
| `services/sea/*` (Phase 1-6) | `worker/tasks/*` for non-SEA tasks (commerce ops, payouts, etc.) |
| `core/sea/*` (Phase 0+) | Pre-existing Phase 0-3 code in `api/*` (orders, customers, products) — these are out of date and being refactored |
| `graxia/packages/revenue_os/*` (the shim) | Network-level attacks on the host (DDoS, port scanning) |
| `alembic/versions/00[4-6]_*` (SEA migrations) | Social engineering |

---

## Security checklist (before each Phase ship)

- [ ] No new SQL string concatenation (use SQLAlchemy parameterized)
- [ ] No new `eval`/`exec`/`__import__` calls
- [ ] No new PII fields stored unencrypted
- [ ] No new endpoint without a tenant filter
- [ ] No new endpoint without an audit event
- [ ] `verify_chain()` returns `True` at the latest commit
- [ ] All secrets loaded via `services/sea/secrets.py` (no `os.getenv` in business code)
- [ ] All webhooks verify HMAC before parsing
- [ ] `uv run pytest tests/test_sea_resilience.py` passes (concurrent + audit corruption + chaos)
- [ ] No new dependency without a security review

---

## Threat-model changes since Phase 0

- **Phase 1** added: AES-GCM PII encryption (was stub)
- **Phase 2** added: kill switch + payment quota (1 channel per quarter)
- **Phase 3** added: read-only pilot enforcement (3 layers)
- **Phase 4** added: 2-person approval + cross-tenant 404 (was 403/404 oracle)
- **Phase 5** added: mock-mode env contract, Stripe + Shopify HMAC verifiers
- **Phase 6** added: per-leg skip-if-done, atomic fold_leg_results

Each phase's threat-model delta is documented in
`docs/superpowers/specs/2026-08-30-graxia-sea-proof-to-profit-design.md`.
