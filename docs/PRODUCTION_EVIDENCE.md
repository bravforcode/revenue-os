# Revenue OS v2 — production evidence and release gates

This document is a release-control record, not a production-readiness claim.
It describes what must be proven before the paid merchant beta is enabled and
links the primary documentation used for the design.  The accompanying
[`scripts/evidence_manifest.py`](../scripts/evidence_manifest.py) records
operator-supplied evidence pointers locally; it does not call Stripe, Resend,
PostgreSQL, or any other provider and it cannot prove that a pointer is true.
During the candidate session, separate read-only provider probes were run for
Stripe account/catalog/webhook visibility and Resend domain visibility.  No
Checkout Session, charge, email send, webhook registration, or provider write
was performed.  A private GitHub repository and PR were created for the
candidate, but no merge, production migration, Railway deployment, or release
tag was performed.

## Research provenance and evidence labels

Root used the Perplexity Browser Deep Research plugin for two evidence-first
research runs.  The visible reports and source panes were inspected on
2026-09-08.  The reports were useful for finding current primary URLs, but they
did not inspect this repository or any provider account.  The session links are
included for provenance only: [production-readiness report](https://www.perplexity.ai/search/c3567eb2-cd2a-488a-b0df-b7c2034cf54c?preview=1)
and [provider-activation report](https://www.perplexity.ai/search/3e13b2c1-624c-44fc-84a1-2a65b8f1abc3?preview=1).

Every conclusion below is labelled as follows:

- **(A) Source fact** — directly stated in a linked primary document.
- **(B) Engineering inference** — a conservative recommendation derived from
  the source fact and this repository's failure modes.
- **(C) Evidence still required** — something only the operator, provider
  dashboard, disposable database, or running system can establish.
- **(L) Local observation** — measured in this worktree during this task. It is
  reproducible local evidence, but it is not a source fact or production proof.

## What is implemented locally

- **(L)** The canonical `active_outreach` price invariant in this worktree is
  `unit_amount=200000` minor units and `currency=THB`; the API presents
  THB 2,000/month.  This is a code/test invariant, not evidence that a live
  Stripe Price exists or is active. **(A)** Stripe's currency reference and
  Price APIs are the authority for the provider-side object:
  [currencies](https://docs.stripe.com/currencies),
  [create a Price](https://docs.stripe.com/api/prices/create), and
  [manage Prices](https://docs.stripe.com/products-prices/manage-prices).
- **(L)** Checkout and subscription synchronization in this worktree validate the server-owned
  Price identity, currency, interval, quantity, and amount.  A request cannot
  supply its own amount or tenant.  Stripe's subscription change guidance is
  the reference for changing an existing recurring Price:
  [change a subscription price](https://docs.stripe.com/billing/subscriptions/change-price).
- **(L)** The candidate is committed on `feat/production-to-money` at
  implementation revision `f2b1153b9abed186d3f34657aa3e6d49e682d450`
  (50 commits ahead of local `master`) and pushed to
  [`bravforcode/revenue-os`](https://github.com/bravforcode/revenue-os).  PR
  [#1](https://github.com/bravforcode/revenue-os/pull/1) is open against
  `master`; PR CI run `34160038470` for this revision passed dashboard,
  lint/no-DB, full Postgres+Redis, and migration-proof jobs.  The PR is not a
  merge or production-approval record.
  The worktree still has only the user-owned dirty
  `dashboard/tsconfig.tsbuildinfo`; its SHA-256 before handoff was recorded
  locally as
  `1ED2ECC395A8FBF0BB999E72AB7FC6615CEAE9070B8EE128AEDC0453154AC326`.
  Recheck the hash immediately before any staging because that file must not be
  included in a candidate commit.
- **(L)** Focused billing/API/gateway tests, dashboard component tests,
  TypeScript checking, Ruff, the full disposable-database backend suite, and
  `git diff --check` were run locally.  GitHub CI independently passed the
  dashboard build/e2e job, lint/no-DB job, and full suite/migration job.  These
  are code/CI evidence only; they do not establish a live payment, provider
  approval, production migration, or deployment.
- **(L)** The mutually-referencing approval/draft foreign keys now use named
  `use_alter=True` constraints matching the baseline migration.  The isolated
  outreach billing test subset passed `10` tests and metadata table sorting
  passed with warnings treated as errors; no database outside the disposable
  test database was changed.
- **(L)** GitHub Actions now uses `actions/checkout@v5`,
  `actions/setup-node@v5`, and `actions/setup-python@v6`; the CI run above
  completed without the former Node.js 20 deprecation annotation.
- **(L)** `.env.example` keeps `OUTREACH_ENABLED`, every delivery-channel flag,
  and the kill switch disabled by default.  This is a default, not proof of the
  flags in a deployed runtime.
- **(L)** No complete secret value was committed, sent to a provider, or added
  to GitHub/Vercel/Supabase.  A local diagnostic nevertheless emitted short
  prefix fragments for a few values before the output was stopped; treat the
  live Stripe API/webhook material as requiring rotation, and treat the
  encryption key as requiring a versioned cutover plan before rotation.  This
  is a security boundary, not provider-activation evidence.

## Release evidence matrix

The current state is intentionally not release-ready.  `pending` means the
artifact is still required; it is not an incident and it is not permission to
enable a flag.

| Gate | Exact artifact to record | Pass criterion | Current blocker |
|---|---|---|---|
| `branch_review` | Reviewed diff/PR, reviewer decision, test logs, secret/dependency scan, and hash of the preserved `dashboard/tsconfig.tsbuildinfo` | Two-person review accepts only intended files; all required CI/security checks are green; no user-owned build-info file is staged | PR #1 is open and CI run `34160038470` is green, but independent reviewer decision/two-person sign-off and protected-branch settings are not recorded; GitHub API returns 403 because private-repository branch protection requires a paid plan; the user-owned build-info file remains unstaged |
| `backup_restore` | `pg_dump -Fc` checksum, restore log into a newly created disposable database, schema/row comparison, and cleanup log | Restore completes with `pg_restore --exit-on-error`; differences are zero or explained; source remains untouched | Local disposable rehearsal passed: 65 tables, sentinel `1 -> 1`, revision `010_outreach_billing`, dump SHA-256 `00ab2990b9c93a7649c66b26b56dac8030ca0383ee34227562655354cf3a5a20`, and cleanup verified. No shared/production backup was authorized or run |
| `migration_dry_run` | Empty-database chain log for 003, plus revision-aware 009/010 dry-run log against a restored copy (with starting Alembic revision) | 003 succeeds on the empty proof database; 009/010 apply only when pending on the restored revision; recovery decision is documented; no shared DB is touched | Local baseline/isolated migration proofs passed (including 003→010); local dev DB is at `008_user_accounts`. Approved deployment window and target database are not supplied; shared/production DB remains untouched |
| `production_config` | Secret-manager references (not secret values), 32-byte encryption-key check, JWT/CORS review, PostgreSQL/Redis connectivity checks, and flag snapshot | Production refuses missing/placeholder JWT or encryption material; explicit CORS; least-privilege identities; all outreach/channel flags remain false | Local `.env` has a 32-byte base64-decoded encryption key but points PostgreSQL/Redis at `localhost` and lacks `JWT_SECRET`, `CORS_ORIGINS`, live outreach Price/checkout settings; no secret-manager references or production runtime were inspected and no flag was enabled |
| `billing_provider` | Live Stripe Product/Price IDs, dashboard status, webhook endpoint ID, signed event IDs, and verified email-domain/provider records | Operator verifies live recurring THB 2,000 Price and webhook signing; tenant ownership is recorded; no generated/test Checkout URL is used as proof | Read-only Stripe account/catalog probes found no matching active or inactive recurring THB 2,000 Price in returned pages; three existing webhook endpoints were visible but none was proven to be this outreach endpoint. Resend `/domains` returned HTTP 400. No charge, Checkout Session, email send, webhook registration, or provider approval was established |
| `paid_design_partner` | One tenant/member record, verified live subscription/payment event tied to that tenant, consent text/time/method, verified recipient address, draft/approve/resume IDs, provider acceptance/delivery/reply IDs, and pause/opt-out/follow-up cancellation logs | One paid tenant and consenting recipient receive only the manually approved email; reply pauses; opt-out suppresses; queued follow-up is cancelled; deal link outcome is recorded | Proof has not been executed; flags must stay false |
| `evidence_capture` | Redacted evidence manifest, message/audit IDs, tenant ID, Stripe event/invoice ID, provider webhook IDs, and final suppression/paused state | IDs are cross-linked, timestamps are unambiguous, and secrets/recipient content are not copied into the manifest | No real event IDs exist in this session |
| `staged_enablement` | Two-phase record: a time-boxed proof-window authorization for one tenant/email allow-list, then final operator sign-off, kill-switch drill, channel/tenant flag snapshot, and a release/tag record appended after final strict approval | Proof phase permits only the named design-partner email path with a kill-switch owner; final phase keeps other channels off and creates a release tag only after every strict gate passes | No proof-window authorization, final operator sign-off, or release tag is authorized yet |

Validate the local pointer structure with:

```powershell
uv run python scripts/evidence_manifest.py docs/evidence/manifest.example.json
uv run python scripts/evidence_manifest.py path\to\manifest.json --strict
```

The example intentionally remains pending.  Passing the validator means only
that the manifest is structurally safe; it does not make the evidence real.

## Safe operator sequence

1. **Review the branch.** Inspect the complete tracked and untracked diff,
   preserve user edits, exclude `dashboard/tsconfig.tsbuildinfo`, run the
   focused and full applicable tests, secret/dependency scans, and obtain an
   independent review.  Do not merge or push until the review decision is
   recorded.
2. **Back up and rehearse restore.** Use a least-privilege operator identity to
   create a custom-format PostgreSQL dump and restore it into a newly created,
   disposable database.  PostgreSQL documents the relevant tools in
   [`pg_dump`](https://www.postgresql.org/docs/current/app-pgdump.html) and
   [`pg_restore`](https://www.postgresql.org/docs/current/app-pgrestore.html).
   Compare schema, row counts, constraints, and representative tenant/audit
   rows; retain checksums and logs without copying message bodies or secrets.
3. **Dry-run migrations.** Prove the complete chain, including 003, against a
   newly created empty disposable database. Separately restore a database at
   its recorded revision (normally 008 for this branch) and run only pending
   009/010 with the repository's Alembic environment; do not replay 003 over an
   already stamped/restored schema. Record the starting revision, each
   migration output, final revision, and application compatibility review.
   Alembic's operational reference is
   [`Operations`](https://alembic.sqlalchemy.org/en/latest/ops.html). Run the
   corresponding migrations against shared/production only inside an approved
   window.
4. **Prepare production configuration.** Store JWT, PostgreSQL, Redis,
   Stripe, provider, and encryption material in an approved secret manager;
   record only secret references.  Use a randomly generated 32-byte encryption
   key, explicit CORS origins, least-privilege database/provider identities,
   rotation ownership, and a tested recovery path.  NIST's key-management
   guidance and OWASP's [Secrets Management Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Secrets_Management_Cheat_Sheet.html)
   and [Cryptographic Storage Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Cryptographic_Storage_Cheat_Sheet.html)
   are design references, not evidence that this deployment is configured.
5. **Create and verify provider objects.** In live Stripe mode, create or
   select the server-owned recurring Price and register a webhook with a real
   signing secret.  Verify raw-body signature handling, timestamp tolerance,
   event-id deduplication, and entitlement reconciliation using the official
   [webhook](https://docs.stripe.com/webhooks), [signature](https://docs.stripe.com/webhooks/signature),
   [Checkout fulfillment](https://docs.stripe.com/checkout/fulfillment), and
   [testing](https://docs.stripe.com/testing) documentation.  A Checkout
   completion page is not entitlement evidence; a signed, reconciled event is
   required.  For email, verify the sending domain and webhook signature using
   Resend's [domain verification](https://resend.com/docs/api-reference/domains/verify-domain),
   [webhook verification](https://resend.com/docs/webhooks/verify-webhooks-requests),
   [event catalog](https://resend.com/docs/webhooks/event-types), and
   [inbound receiving](https://resend.com/docs/dashboard/receiving/introduction)
   documentation.  Resend/Svix dashboard state is still (C) evidence required.
6. **Run one paid proof.** Use one tenant with an explicit membership/admin,
   one verified email account, one recipient who gave specific consent, and a
   low rate limit.  Obtain a written, time-boxed proof-window authorization
   that names only this tenant/email allow-list and a kill-switch owner; this
   is not general beta enablement and is not the final strict-manifest pass.
   Import paused, draft, manually approve, and explicitly
   resume.  Verify reply pause, opt-out suppression, queued follow-up
   cancellation, and the merchant's deal-link outcome.  Do not use scraped
   profiles, a test Checkout session, a generated URL, or a manually marked
   “won” deal as payment proof.
7. **Capture and reconcile.** Store redacted IDs and timestamps for the Stripe
   event/invoice, tenant, message, audit, provider acceptance/delivery/reply
   webhooks, and final pause/suppression state.  For unknown send outcomes,
   reconcile by provider identity before retrying; never clear an idempotency key
   or blindly resend.
8. **Enable in stages.** Keep broad beta/channel flags false.  A narrowly
   allow-listed, time-boxed proof window may be enabled only under the
   authorization in step 6; it must have no general tenant access and no
   release tag.  After proof, reconcile the evidence, pass the strict manifest,
   run the kill-switch drill, and obtain final operator sign-off.  Expand to
   another channel only after that provider's own app-review, permission,
   consent/window, webhook, quota, and production evidence are recorded.
   Create a release tag only after the final phase passes.

## Provider activation boundaries

**(A)** The following primary pages describe product/API requirements.  An API
existing or an adapter passing a unit test is not provider approval:

- Meta/Instagram/WhatsApp: [WhatsApp Cloud API overview](https://developers.facebook.com/docs/whatsapp/cloud-api/overview),
  [send messages](https://developers.facebook.com/docs/whatsapp/cloud-api/guides/send-messages/),
  [Instagram App Review](https://developers.facebook.com/docs/messenger-platform/instagram/app-review/),
  [Instagram platform review](https://developers.facebook.com/docs/instagram-platform/app-review/),
  and [Meta App Review](https://developers.facebook.com/docs/resp-plat-initiatives/individual-processes/app-review/).
- TikTok: [Content Sharing Guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines)
  and [Content Posting direct post](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post).
- YouTube: [quota and compliance audits](https://developers.google.com/youtube/v3/guides/quota_and_compliance_audits).
- LinkedIn: [Community Management App Review](https://learn.microsoft.com/en-us/linkedin/marketing/community-management-app-review).
- X: [API rate limits](https://docs.x.com/x-api/fundamentals/rate-limits).  Any current
  pricing/plan figure must be reconfirmed in the operator's X account; this
  document does not assert a free-tier or paid-tier entitlement.
- Threads: [create an app with the Threads API use case](https://developers.facebook.com/docs/development/create-an-app/threads-use-case/).
- LINE: [verify webhook signature](https://developers.line.biz/en/docs/messaging-api/verify-webhook-signature/)
  and [build a bot](https://developers.line.biz/en/docs/messaging-api/building-bot/).
- Pinterest: the research surfaced provider/community guidance about access
  tiers, but no current primary approval page was accepted as proof here. Treat
  public production access as **(C)** until the operator records the current
  Pinterest developer-dashboard decision and scopes.

The first proof is intentionally email-only.  Do not enable any Meta, TikTok,
YouTube, LinkedIn, X, Pinterest, Threads, LINE, Messenger, Instagram, or
WhatsApp path merely because code or an API token exists.

## Security, CI, and provenance references

**(A)** Use [GitHub protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches),
[secret push protection](https://docs.github.com/en/code-security/concepts/secret-security/about-push-protection),
and [SLSA provenance](https://slsa.dev/spec/v1.0/provenance) as release-process
references.  They do not prove this branch is protected or that a build has
provenance; record the actual repository settings and CI run as **(C)**.

**(B)** Require two-person review for migrations, secret/config changes,
provider enablement, and release tags; keep provider webhook secrets and the
encryption master key out of Git, images, logs, manifests, and screenshots;
record rotation and break-glass ownership separately.  These are conservative
engineering controls derived from the NIST/OWASP references, not provider
certifications.

## Prioritized next actions

### P0 — before any paid beta flag

- Review the entire branch diff and exclude the preserved build-info file from
  staging; obtain independent spec and code-quality decisions.
- Run the custom-format backup/restore rehearsal and migration dry run in a
  disposable database.  Do not run 003/009/010 against shared/production until
  a deployment window is approved.
- Verify production secret-manager references, JWT/encryption/CORS/PostgreSQL/
  Redis gates, and the actual runtime flag snapshot.
- In live provider dashboards, verify the THB 2,000 recurring Price, Stripe
  webhook signing, Resend sending domain, verified sender, inbound webhook
  signature, and tenant membership.  Record IDs; do not paste secrets.
- Complete the one-tenant, one-consenting-recipient email proof and capture all
  event/audit/provider IDs plus final pause/suppression state.
- Run the strict manifest check and obtain final operator sign-off.  Keep all
  broad beta/channel flags false if any gate is pending or blocked; only the
  separately authorized, time-boxed proof window may be active before final
  strict approval.

### P1 — immediately after the first proof

- Execute and record the global/channel kill-switch drill and unknown-outcome
  reconciliation procedure.
- Review audit retention, encrypted-body purge, suppression handling, reply
  pause, follow-up cancellation, bounce circuit breaker, and tenant isolation.
- Add redacted evidence retention and incident ownership; test backup expiry and
  key-rotation recovery on disposable data.

### P2 — only after email evidence is accepted

- For each additional channel, complete its current app review/business
  verification/scopes/consent-window/quota/webhook evidence separately.
- Enable one channel at a time with a tenant allow-list, low rate limit, and a
  rollback/kill-switch record.  Never infer approval from adapter coverage or a
  successful test request.

## Exact verification checklist

- [ ] `python scripts/evidence_manifest.py ...` returns deterministic JSON with
      no `secret_like_value` or unsafe-reference errors.
- [ ] Strict manifest has all eight required IDs, each `passed`, with at least
      one redacted evidence pointer and operator sign-off.
- [ ] `dashboard/tsconfig.tsbuildinfo` hash is rechecked and the file is not
      staged.
- [ ] Diff review, focused/full tests, Ruff, dependency scan, secret scan, and
      CI results are attached to `branch_review`.
- [ ] `pg_dump -Fc` checksum, disposable `pg_restore` result, and schema/row
      comparison are attached to `backup_restore`.
- [ ] Migration 003 succeeds in the empty-database chain proof; pending 009/010
      succeed on the restored database at its recorded revision and have an
      approved production window before any shared-DB execution.
- [ ] Production config shows a 32-byte encryption key, non-placeholder JWT,
      explicit CORS, least-privilege PostgreSQL/Redis identities, and all flags
      false.
- [ ] Live Stripe and email provider dashboard evidence contains real object/
      event/webhook IDs; no test or generated Checkout URL substitutes for it.
- [ ] A time-boxed proof-window authorization names exactly one tenant/email
      allow-list and a kill-switch owner; broad beta flags remain false.
- [ ] One consenting recipient completes draft → manual approve → explicit
      resume → reply/pause → opt-out/suppression → follow-up cancellation, with
      provider and application IDs captured.
- [ ] Kill-switch drill, unknown-outcome reconciliation, audit/retention review,
      and operator sign-off are recorded before a release tag.

## What research cannot establish

Research and local tests cannot establish the current contents of the shared or
production database, a successful restore, an approved migration window, the
values or custody of runtime secrets, the status of any Stripe Product/Price or
payment, Resend domain/webhook verification, provider app review, delivery or
reply events, consent from a real recipient, or the safety of a deployment.  It
also cannot establish revenue, deliverability, ROI, or permission to turn on a
channel.  Only redacted operator evidence from the actual accounts and running
system can close those gates.
