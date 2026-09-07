# Outreach activation and incident runbook

## 1. Safe preparation

1. Keep `OUTREACH_ENABLED=false` and every channel flag false. Back up the target
   database and verify restoration in an isolated environment.
2. Run empty and existing-008 migration tests. Inspect the exact target database,
   then run `uv run python -P -m alembic upgrade head` only during the approved
   deployment window. No migration was applied to a shared application DB during
   development. 009/010 do not offer destructive downgrades.
3. Configure JWT, explicit CORS, PostgreSQL, Redis and a securely provisioned
   32-byte base64 `ENCRYPTION_KEY`. Do not print or put real keys in this file.
4. Persist a real tenant membership for each operator. Ambiguous memberships are
   denied; neither X-Tenant-ID nor a form field repairs missing ownership.
5. Run the API and Celery worker/beat with identical configuration. Inspect the
   registered `outreach_tick` task and periodic schedule before enabling a flag.

## 2. Billing and account setup

Configure `OUTREACH_STRIPE_PRICE_ID` as an active recurring monthly price of
200,000 minor units (THB 2,000), `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` and
`OUTREACH_CHECKOUT_HOSTS`. Create checkout through tenant-admin
`POST /api/auto-post/billing/checkout`; never accept a client amount or tenant.

Register either canonical `/api/webhooks/stripe` or dedicated
`/api/auto-post/billing/webhook` for checkout completed/expired, subscription
created/updated/deleted and invoice lifecycle events. Both require real valid
signatures; placeholder secrets do not authorize these routes. The existing SEA
diagnostic webhook is separate and must not be confused with outreach billing.
Verify entitlement via `/api/auto-post/billing/status` after event processing.
Duplicate events are harmless; retry failures rather than manually setting active.

Create a connection through the integrations page or tenant-admin API. Supply
`access_token`, provider `account_id`, and `webhook_secret` in the encrypted
credentials object. Meta challenge verification also needs
`webhook_verify_token`. For email, supply a provider-verified `from_email` and a
receiving-domain `settings.reply_alias`; use Resend's Svix signing secret.
Provider callback URL: `/api/auto-post/webhooks/{connection_uuid}`. Verify its
challenge/signature and subscription using a controlled test event.

Read `/capabilities` for disabled flags, entitlement and connection blockers.
Record actual provider approval/test evidence before enabling an account.
Do not label manual evidence entry as automated OAuth verification.

For X recipient eligibility or LINE friendship, an admin records independently
verified evidence through `POST /api/auto-post/contacts/{id}/verify-eligibility`
with `{"evidence": "Verification details", "eligible": true}`. Use `false` to
revoke eligibility. This does not grant consent or refresh a conversation window;
those remain separate send gates. Evidence, actor and time are recorded on the
lead, and the change is audited. Other channels reject this endpoint.

## 3. First permissioned beta proof

Use one merchant tenant, one verified email account, one explicitly consenting
recipient, and a low rate limit. Record consent source/time and recipient timezone.
Import the lead (paused), add its contact, draft and manually approve a message,
then explicitly resume. Enable only email and the global feature for this test.

Capture evidence without secrets: subscription event/tenant identifiers,
message/audit IDs, provider acceptance ID, delivery/reply webhook IDs and final
suppression/paused state. Send an opt-out reply from the controlled recipient;
verify queued follow-ups cancel and no further outbound call occurs. Qualify a
separate consenting conversation, create a merchant deal link, and record its
outcome. A manually marked won deal is not proof of payment.

Only after real, permissioned, paid design-partner evidence and all verification
gates pass may an operator approve a beta release/tag. Tests or a generated
checkout URL are not substitutes. Do not send to scraped profiles for this proof.

## 4. Emergency stop and uncertain writes

Set `OUTREACH_KILL_SWITCH=true` and disable the affected connection/channel.
Existing money kill switch also gates outreach. Inspect all `sending`,
`processing`, `unknown` and `pending` ledger rows before restarting workers.

For an unknown outcome, search provider records using stored identity/checkpoint
and timestamps. Do not clear the idempotency key, recreate the message, or retry
blindly. Record the evidence and reconcile through a reviewed maintenance change.
There is intentionally no one-click retry for unknown sends. A failed pre-send
gate can be corrected and the unsent draft reviewed again.

Bounce circuit breaker disables the connection when its configured threshold is
reached (default 30%, at least 20 observations). Inspect list provenance, sender
reputation and provider diagnostics. Enabling again requires recorded operator
verification; it is not an automatic timer-based restart.

## 5. Retention and key rotation

The worker purges expired encrypted message bodies while retaining minimal
delivery/audit/suppression records. Restrict who can read decrypted conversation
DTOs. Suppression hashes are pseudonymous identifiers, not anonymous data.

Rotation is an offline maintenance operation in this version, not a zero-downtime
KMS feature. Stop API writes and workers; back up ciphertext and retain the old
master securely. In a reviewed transaction, decrypt every credential/message/
publication envelope with the old key and re-encrypt with the new key using the
same tenant, record ID and purpose. Verify all rows and roll back the entire
transaction on any authentication failure. Only then change the external master
and restart. Other existing Revenue OS encrypted data shares the secrets backend
and must be included in the rotation inventory. Never simply replace the key:
that makes old ciphertext unreadable. Keep recovery material under restricted
access until restore verification and backup retention requirements are met.

## 6. Rollback

Disable outreach and stop its worker schedule while retaining the current
application and schema. Deploy an older application only after verifying its
compatibility with post-009 Lead data: `NURTURE`, nullable email, and the same
email in different tenants can break pre-009 assumptions. An arbitrary pre-009
build is not a safe rollback target. Do not downgrade 009/010, drop
merchant data, or re-run a baseline stamp against an unknown database. Restore
from the verified backup only when a reviewed recovery plan requires it. Preserve
provider identities, audit records and suppressions across rollback.
