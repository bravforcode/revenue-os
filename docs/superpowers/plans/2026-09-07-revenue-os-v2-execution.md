# Revenue OS v2 execution record

Approved scope: paid merchant-tenant design-partner beta. Target existing
`feat/production-to-money` worktree, baseline `2398483`. Preserve pre-existing
`dashboard/tsconfig.tsbuildinfo` changes. Auto-Post remains an independent source.

## Product decisions

- Active Outreach recurring subscription: THB 2,000/month, server price ID.
- Eight publishing adapters and six messaging adapters, default disabled.
- Credentials encrypted in PostgreSQL using AES-GCM and external master key.
- Discovery includes sessionless public connectors, disabled until an explicit
  source policy allowlist permits them. No authenticated scraping or bypasses.
- Merchant deals use merchant-supplied HTTPS quote/payment links.
- Email is the first permissioned beta proof; activation needs real credentials.
- Workflow: discover/import, score, approve, contact, reply, qualify, quote, close.

## Execution checklist

- [x] Repair baseline: stale tenant-header test and payout import failure.
- [x] Restore frozen 003 core schema baseline, reconnect 004; verify empty and
  existing-008 upgrades using disposable databases, without migrating production.
- [x] Extend existing Lead; add tenant-owned connections, contacts, campaigns,
  messages, suppression, deals, publication attempts; migration 009.
- [x] Encrypt credentials and message bodies; capability registry; deterministic
  scoring and hash-chain audits; durable database idempotency and Redis rates.
- [x] Policy gates: tenant entitlement, feature, connection, approval, consent,
  provider conversation window, suppression, quiet hours, kill switch.
- [x] Durable sequence: days 0/3/7/14/30, email default; day 14 manual review;
  reply pauses and cancels pending sends; explicit manager resume.
- [x] Lock/claim send intent before provider call; ambiguous failures require
  reconciliation, never blind resend; verified webhooks with durable replay guard.
- [x] TH/EN/ID draft templates; optional cached AI drafts; 90-day encrypted body
  retention, persistent suppression; configurable circuit breaker.
- [x] Adapt eight publishers; implement Email/LINE/Messenger/Instagram/WhatsApp/X
  messaging contracts and provider-specific request/response tests.
- [x] Public discovery connectors, provenance, robots/policy checks and blocking
  on authentication challenges, denial or CAPTCHA.
- [x] Authenticated tenant APIs for leads/import, messages, campaigns, connections,
  capabilities, deals/quotes, discovery, stats and subscription checkout.
- [x] Migration 010 subscription ownership/product/periods; signed, durable,
  idempotent Stripe lifecycle events with server-side price verification.
- [x] Dashboard leads/outreach/pipeline/integrations, strict DTOs, route fixes,
  frontend component and browser coverage.
- [x] Full backend/lint/migration/dashboard verification and separate spec/code
  reviews; document activation, key rotation, rollback and incident runbooks.
- [ ] Real permissioned beta proof and release tag only after evidence exists.

## Baseline evidence from planning

Full pytest: 1,275 passed, 3 failed, 1 skipped. Ruff api/services/scripts passed.
The failures are one stale tenant middleware expectation and two payout owner
email cases caused by an invalid top-level import. Existing migration chain starts
at 004 and cannot build core tables on an empty database. Database tests currently
create schema from ORM metadata, so they do not prove migration correctness.

## Completion policy

Record actual test outcomes and remaining provider activation requirements.
Contract tests do not establish live provider eligibility or beta readiness.

## Implementation evidence and review checkpoints

- Baseline failure regressions repaired; frozen migration chain now builds an
  empty database and upgrades existing 008 without rebuilding it. Removed the
  empty local Alembic package initializer that shadowed the installed library.
- Schema, policy/crypto, adapters/discovery and billing received separate spec
  and quality reviews. Review findings drove real regression tests: tenant/lead
  contact FKs, DST windows, cookie/auth leakage, missing media, Stripe event
  concurrency, expired checkouts, stable idempotency parameters and audit order.
- Shared audit helper now serializes legacy and outreach appenders. Concurrent
  PII purges claim and flush their batch before auditing. New worker owns its
  engine inside each event loop rather than reusing a closed-loop pool.
- Service/API review fixes cover stale dispatch clocks, non-text replies,
  malformed/future inbound timestamps, approval renewal, cancelled-body retention,
  campaign disabling, publication claim races, multi-lead webhook lock order and
  early delivery callbacks. Latest dedicated service/API run: 21 passed.
- Dashboard has six component regressions and two Chromium workflows. Types and
  production build pass. Visual inspection led to a collapsible mobile menu.
- Full isolated run after broad integration: 1,455 passed, one failed, one
  skipped. The sole failure was an undeclared JWT test import; changed to the
  project's PyJWT dependency and targeted tests passed.
- Final full isolated backend regression: **1,461 passed, one skipped**, 1,004
  warnings, 359.54 seconds. Evidence: `artifacts/outreach-final-regression.xml`.
  The late admin X/LINE eligibility endpoint was then reviewed separately and
  the complete outreach API/service subset rerun: **22 passed**, one warning.
  Eligibility evidence does not grant consent or refresh conversation windows.
- Scoped Ruff (`api`, `services`, `scripts`, outreach and boundary tests) and
  `git diff --check` passed. Existing whole-repository lint debt was not claimed
  clean. Dashboard: **six component tests, two Chromium tests**, typecheck and
  production build passed; npm audit reported zero vulnerabilities. CI configured
  but not remotely executed. Tests use fake provider transports, not live calls.
- Existing user-owned `dashboard/tsconfig.tsbuildinfo` was preserved. Worktree
  remains uncommitted on `feat/production-to-money`; no merge or cleanup.

## Explicit release limitations

- No live provider send, payment, deployment, commit, push, or tag was performed.
- Public unauthenticated waitlist records are not automatically assigned to a
  merchant tenant. That needs an authoritative ownership rule; authenticated
  import/discovery is available instead.
- Redis budgets are fixed hourly/daily windows, not sliding token buckets. AI
  guard limits request counts and output tokens, not proven monetary spend.
- X/LinkedIn publishers are text-only; YouTube accepts bounded 20 MiB video
  content and publishes privately; TikTok publishes SELF_ONLY. Provider app
  approvals remain operational prerequisites.
- Key rotation is controlled offline maintenance, not automated KMS rotation.
  Merchant deal outcomes are operator-recorded, not payment-confirmed.
- The real permissioned paid design-partner proof remains unchecked by design.
