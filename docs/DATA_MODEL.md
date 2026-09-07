# Outreach data model

| Record | Tenant boundary and purpose |
|---|---|
| Lead (extended existing model) | Non-null tenant; case-insensitive tenant/email uniqueness when email exists; legacy rows assigned `__legacy_unassigned__`; existing score/notes types preserved |
| LeadContact | Tenant + lead ownership; channel address, permission evidence, verified inbound context; same address unique per tenant/channel |
| ProviderConnection | Tenant/provider/account uniqueness; encrypted credential blob; default disabled; verification evidence and bounded non-secret settings |
| OutreachCampaign | Tenant sequence copy/language; disabled until explicit enable |
| OutreachMessage | Composite tenant/lead/contact ownership; encrypted payload, provider identity, durable idempotency key, claim expiry, retention deadline, status |
| OutreachSuppression | Tenant/channel/address hash; persists after message body retention |
| Deal | Tenant/lead ownership; operator-managed open/won/lost outcome; optional external merchant HTTPS checkout |
| PublicationAttempt | Tenant connection, encrypted payload, idempotency key, status and durable provider checkpoint |
| Subscription (extended) | Tenant/product/customer/price binding; frozen pending checkout intent; current Stripe lifecycle controls entitlement |
| WebhookEvent (reused) | Provider-scoped durable replay identity; outreach stores minimal metadata, not raw message bodies |
| Approval/AuditLog (reused) | Object-bound manual approval and hash-chain audit records; outreach does not inherit global wildcard approval |

Migration 003 is a frozen historical baseline, not `Base.metadata.create_all`.
004 points to 003. Migration 009 adds outreach without rebuilding existing 008
data. It rejects ambiguous legacy email collisions before mutation. Migration
010 adds subscription ownership and durable checkout fields. 009 and 010 are
forward-only: rollback disables the feature and rolls back application code,
not a destructive downgrade of merchant data. Any older application build must
be verified against the changed Lead enum/nullability/tenant-email contract;
keeping the current build with outreach disabled is the safe default.

Composite message contact FK includes `(tenant_id, lead_id, contact_id)`, so
even a different lead's contact within the same tenant is rejected by the DB.
Legacy sentinel rows remain quarantined until an operator can prove ownership;
never mass-assign them to the current session tenant.
