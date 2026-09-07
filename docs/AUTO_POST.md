# Revenue OS v2 — merchant outreach beta

Status: implementation under verification. No live-provider eligibility, paid
design-partner outcome, deployment, or release tag is established by unit tests.
The source Auto-Post repository remains independent; this package has no runtime
imports from `backend.*` or filesystem links to that repository.

## Boundaries

`api/auto_post` → tenant-owned `services/auto_post` → PostgreSQL delivery ledger
→ Redis budget reservation → asynchronous provider adapter.

- A persisted TenantMembership and authenticated user establish tenant access.
  A request header or body cannot select a foreign tenant. Legacy unassigned
  leads cannot be sent. Admin role manages billing and connections; manager
  role manages prospects, drafts and approvals; viewer role reads tenant data.
- Subscription billing is THB 2,000 monthly for `active_outreach`. The server
  supplies and validates the Stripe price. Merchant deal checkout URLs are
  external HTTPS links; marking a deal won records an operator decision, not a
  verified payment or Revenue OS quota credit. No Stripe Connect is introduced.
- Every outbound message needs explicit object-bound human approval. Existing
  global auto-approve wildcards do not authorize outreach. Approval is not a
  guarantee of sending: all policy facts are checked again at dispatch.
- Reply handling pauses the lead and cancels unsent follow-ups. Opt-out also
  creates persistent channel/address suppression. Explicit resume never removes
  suppression or substitutes for consent.

## Provider contracts

Publishing: Facebook, Instagram, TikTok, X, Threads, LinkedIn, Pinterest, YouTube.
Messaging: email (Resend), LINE, Messenger, Instagram, WhatsApp, X.

The adapter table is intentionally narrower than provider marketing claims:
X and LinkedIn publishing are text-only; Pinterest requires an image; TikTok
uses SELF_ONLY video publishing; YouTube uses resumable private video uploads.
Instagram uses Instagram Login business credentials consistently in both
transports. Threads uses its own API host. Provider permissions, app review,
verified sender/domain, account limits and webhook subscriptions must be checked
for each merchant. An adapter passing a contract test does not prove these.

IG/Threads containers, TikTok publish IDs and YouTube resumable sessions produce
durable checkpoints. Persist `pending` checkpoints before another request.
Timeouts, malformed responses and ambiguous provider failures become `unknown`;
never automatically create another send or publication for an unknown result.

## Policy and storage

Sending defaults off globally and per channel. Additional gates cover active
subscription period, enabled/verified connection, consent, suppression, pause,
kill switch, explicit approval, and provider conversation eligibility.
Quiet hours permit weekdays 09:00–18:00 in the recipient's IANA timezone.
Unknown timezone is blocked. Messenger/Instagram require a recent inbound
window; WhatsApp outside its window requires an approved template; LINE and X
have their own eligibility requirements. These safeguards are not a legal
compliance certification.

Credentials and message bodies use versioned AES-GCM envelopes with per-record
HKDF keys and authenticated tenant/record/purpose binding. The 32-byte master is
supplied externally by the existing secrets backend, not stored in PostgreSQL.
EnvBackend is implemented; the legacy VaultBackend remains a stub and is not
claimed as a working KMS integration. Credentials never appear in read DTOs.
Contact addresses and ordinary lead fields are not encrypted by this envelope;
restrict DB access and backups accordingly.

Redis reserves fixed UTC hourly/daily budgets atomically (defaults 50/200), not
a sliding token bucket. Failed attempts consume the reserved budget. Redis
failure blocks sending. PostgreSQL owns idempotency and durable send intents;
Redis is not the delivery ledger. The recipient lead lock serializes dispatch
against inbound pause/suppression processing.

Sequence schedule: days 0, 3, 7, 14, 30 from first touch. Email is the default.
TH/EN/ID drafts include opt-out text. Day 14 is never an automatic approval.
Optional AI copy requires both `OUTREACH_AI_ENABLED` and per-request opt-in;
it sends the supplied name/company/offer to the configured Anthropic model.
The seven-day Redis cache is encrypted and tenant-bound. Atomic request budgets
limit calls to 5/hour and 20/day per tenant, 200/day globally, with 500 maximum
output tokens. These are call limits, not a proven monetary cost cap. Only actual
returned provider token counters are recorded; cache hits do not claim new usage.
Missing configuration, Redis failure or provider failure falls back to templates.
Encrypted message payload retention is 90 days; suppression and minimal audit
identity are retained. See the runbook before altering retention or deleting data.

## Discovery

Public discovery uses sessionless requests to explicit source hosts, a recorded
policy reference, robots permission, HTTPS and bounded response sizes. It stops
on redirects, authentication/challenge pages, denials and CAPTCHAs. It does not
use merchant cookies or scrape logged-in pages. Results retain URL, observation
time, content hash and policy provenance; discovery never grants consent.
Enable a source only after current contractual/policy review. Empty structured
data is an empty result, not evidence that a source connector works live.

## Developer verification

From the worktree, `uv run python scripts/test_isolated.py tests -q --tb=short`
runs the backend in a generated PostgreSQL database and removes only that
validated generated database. Migration fixtures independently prove empty and
existing-008 upgrade paths. Never point cleanup tooling at an application DB.

From `dashboard`: `npm ci`, `npm run typecheck`, `npm test`, `npm run build`,
`npx playwright install chromium`, `npm run test:e2e`. Browser tests mock provider
and backend responses; they prove UI behavior, not live integrations. The
Windows Rolldown optional binding is declared to make npm installs reproducible.

New channels need request/response tests, sanitized error handling, policy and
webhook contracts, capability reporting, and explicit activation documentation.
No adapter may silently retry a write with uncertain outcome.
