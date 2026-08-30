# Graxia SEA Proof-to-Profit

**Status:** Design approved in chat; security amendments applied; implementation pending separate approval
**Date:** 2026-08-30
**Primary market:** Thai DTC Shopify merchants
**First expansion corridor:** Thailand → Singapore
**Approval evidence:** User approved the design and security amendments in chat;
no implementation or commit approval is implied.

## 1. Decision

Build a service-first, evidence-first cross-border expansion product. Start with
low-risk paid diagnostics, convert proven work into an agency playbook, and only
then build a public Shopify app.

The product does not sell generic “AI growth.” It answers one expensive question:

> Can this Shopify merchant enter Singapore profitably, and what is the safest
> next experiment?

### Chosen sequence

1. Direct evidence-first service.
2. Repeatable operating playbook.
3. Agency white-label distribution.
4. Public Shopify app after repeated proof.

This sequence minimizes capital, avoids premature integration work, and creates
trust through auditable results.

## 2. Customer and offer

### Initial customer

Thai DTC Shopify merchants showing at least one of these signals:

- international traffic or orders;
- customer questions about shipping or currency;
- unclear contribution margin;
- a small team without a dedicated cross-border operator.

Do not impose a revenue threshold until interviews and paid diagnostics provide
evidence for one.

### Product name

Working name: **Graxia SEA Proof-to-Profit**.

Promise:

> Prove the economics of Singapore expansion before spending on localization,
> advertising, or operations.

### Initial pricing hypothesis

Prices are experiments, not established market facts:

1. **Diagnostic — ฿4,900**
   - CSV/export or screenshots only.
   - Five-day turnaround.
   - Margin, shipping, payment, and market-risk baseline.
   - Credit toward a pilot if purchased within the agreed window.
2. **Singapore Pilot — ฿19,900**
   - Fourteen days.
   - One market-readiness analysis.
   - One pricing or shipping experiment design.
   - Decision memo and implementation checklist.
3. No success fee or recurring retainer until delivery cost, ROI, and willingness
   to pay are proven.

The guarantee is delivery of a bounded evidence pack, not a revenue promise.

## 3. System architecture

### Governing rule

Deterministic calculations first → AI explanation second → human approval before
any action.

LLM output is never the financial source of truth and never receives direct write
access to merchant systems.

### Data flow

```text
Merchant export / approved Shopify read-only data
                    ↓
             Intake + validation
                    ↓
            Canonical revenue model
                    ↓
       Margin / market / shipping engine
                    ↓
        Evidence ledger + assumptions
                    ↓
       Decision memo + experiment card
                    ↓
          Human approval → gated action
```

### Components

#### Intake layer

Accept CSV/export, approved read-only Shopify data, rate sheets, and merchant
assumptions. Validate schema, currency, timezone, duplicates, missing values,
tenant ownership, and import idempotency.

#### Canonical data layer

Normalize into `OrderSnapshot`, `ProductSnapshot`, `CustomerAggregate`,
`MarketScenario`, `CostAssumption`, and `EvidenceRecord`. Every metric stores
source, observation time, confidence, and whether it is an assumption.

#### Decision engine

Compute contribution margin, landed cost, payment fee, shipping and return
exposure, break-even CAC, market readiness, and go/pause/gather-data outcomes.
Business rules remain in the existing Python service boundary. The LLM cannot
calculate money or override policy.

All monetary values carry an ISO 4217 currency code. The report declares a
`reporting_currency`, stores the source currency and timestamped FX rate for
each conversion, and uses UTC for every timestamp. Missing or expired FX data
blocks a go decision rather than silently using a guessed rate.

Reference formulas:

```text
landed_unit_cost = COGS + allocated_freight + allocated_duty
                   + nonrecoverable_import_tax
landed_order_cost = Σ(quantity × landed_unit_cost)
                    + order_shipping_cost + packaging_cost
payment_fee = (payment_rate × amount_collected) + payment_fixed_fee
expected_return_cost = return_rate × (reverse_shipping
                      + restock_loss + refund_leakage)
contribution = net_collected - landed_order_cost - payment_fee
               - expected_return_cost - variable_ad_cost
break_even_CAC = contribution_before_ad_cost
                 / attributed_order_count
```

The same canonical input, reporting currency, FX rates, and assumptions must
produce byte-equivalent metric output. Calculation code has no LLM or random
dependency; property tests and golden snapshots enforce this rule.

#### Report layer

Produce a summary memo, evidence table, risk register, experiment card, and
“known / unknown / prove next” section. Export PDF/CSV/JSON without lock-in.

#### Approval and audit layer

Each recommendation records owner, rationale, expected impact, downside, expiry,
approval state, and audit events.

### Data freshness

Freshness is checked against the report run time in UTC:

- orders/transactions: 24 hours for a live read-only decision;
- products/inventory: 7 days;
- shipping/payment rates: 7 days;
- market, tax, and legal assumptions: 30 days.

Manual historical exports may support a historical baseline, but an expired
source cannot produce a current “go” recommendation. Reports show a visible
warning naming the stale source and the blocked metric.

### Integration stages

| Stage | Data access | Allowed result | Entry gate |
|---|---|---|---|
| 0 | Synthetic/sample | Internal dogfood | Reproducible fixture report |
| 1 | CSV/manual | First paid diagnostics | Stage 0 passes; no P0 security gap |
| 2 | Shopify read-only | Repeatable pilot | Three paid diagnostics pass the criteria below |
| 3 | Explicit approved write scopes | Selected experiments | Read-only pilots and two-person approval pass |
| 4 | Public app/agency | Scale | Repeatable workflow, security review, support model |

Stage 1 → 2 requires three paid diagnostics using the same data contract, at
least 95% required-field completeness (or an explicitly recorded assumption),
report preparation under four person-hours after valid intake, and byte-equivalent
metric output from the same input and pinned assumptions. Any unresolved P0
blocks promotion.

Stage promotion is enforced by a persisted `StageGate` record containing stage,
build identifier, approver roles, approval time, expiry, and scope allowlist.
API, service, worker, CI, and deployment checks must reject a missing, expired,
or skipped gate. An environment variable alone is not a gate.

### Existing repo boundaries

- `channels/shopify.py`: provider adapter boundary.
- `core/scoring.py`: deterministic metrics.
- `services/campaign_service.py`: budget and ROAS logic.
- `services/approval_service.py`: human gate.
- `models.py`: tenant, evidence, and audit entities.
- `worker/`: scheduled reports only in early stages.
- `api/`: authenticated, tenant-scoped endpoints only.

Do not build live integration or a public app before Stage 1 is repeatable.

### Canonical schemas and identifiers

Implement Pydantic v2 contracts in `schemas_pkg/sea_proof_to_profit.py` and
publish their JSON Schema. Required entities and fields:

- `OrderSnapshot`: tenant, source, external order key, occurred time (UTC),
  source currency, item subtotal, discounts, refunds, shipping charged, tax,
  COGS, payment fee, destination country, and item quantities.
- `ProductSnapshot`: tenant, source, external product key, observed time (UTC),
  source currency, price, COGS, and active-market flags.
- `CustomerAggregate`: tenant, pseudonymous customer HMAC, period (UTC), order
  count, net revenue, and return count; no raw email, phone, or address.
- `MarketScenario`: market code, currency, observed time (UTC), FX source,
  shipping assumptions, payment assumptions, tax assumptions, and confidence.
- `CostAssumption`: named value, currency, source, effective time (UTC), expiry,
  confidence, and owner.
- `EvidenceRecord`: source, source checksum, observed time (UTC), metric key,
  value, confidence, assumption flag, and provenance.
- `HypothesisRecord`: claim, prior, test, metric, pass threshold, owner, status,
  opened/closed times (UTC), and evidence references.

Import idempotency key is
`tenant_id + source_system + source_dataset + external_batch_id + source_checksum`.
Snapshot rows additionally require `tenant_id + source_system + external_key +
source_version`. Duplicate keys return the original import result, never a second
financial record. Required-field failures reject the batch; optional-field gaps
produce warnings and block only metrics that depend on them. Raw PII is rejected
by default. A PII quarantine record MAY be created only when all of the
following hold: (a) the workflow is recorded in a `PiiWorkflowRegistry` entry
with a documented legal basis; (b) approval is granted by `graxia_operator` plus
`compliance_reviewer` (two-person, no self-approve); (c) the record is
field-encrypted with a per-record data key wrapped by the deployment secret
manager; (d) default retention is 14 days, hard cap 30 days, after which a
scheduled job MUST hard-delete the row and emit `pii.purged` audit event; (e)
every read or export of the record emits `pii.accessed` or `pii.exported` audit
event naming the requester, purpose, and approver. Approval expiry is 30 days;
no renewal without a fresh two-person approval.

Import idempotency keys MUST be unique per distinct content. When a new batch
arrives with the same idempotency key as a previous batch but a different row
count, schema version, or source-system metadata, the system MUST reject the
new batch with `idempotency_collision` and emit an `import.rejected` audit event;
the previous record is never silently overwritten and never silently extended.
Same-key re-submission of byte-identical content is the only path that returns
the original import result.

## 4. Trust and security gates

### Before any customer data

- Resolve tenant ownership from JWT `sub` through a server-side membership table;
  never trust `X-Tenant-Id`. If a header is present and differs from the resolved
  tenant, return 403. Add a tenant-spoof test.
- Remove default admin credentials and all production secret fallbacks. Define
  deployed as `APP_ENV ∈ {staging, production}`. In those environments missing
  auth configuration fails startup; no development bypass flag is accepted.
  First audit the bypass path in `api/deps.py`, `api/auth.py`, and
  `services/auth_service.py`; add tests for both staging and production.
- Require real Stripe/webhook signature verification and end-to-end tests with
  properly signed payloads, including provider and event identifiers.
- Validate all public order/product inputs server-side; clients cannot choose
  trusted prices.
- Make **every** audit event append-only; no update or delete path exists for
  financial, approval, access, or action events. Financial ledger mutations use
  the audit/ledger path and never update a ledger row, per HR_04/HR_10.
  Tamper evidence uses a SHA-256 hash chain over canonical event bytes plus the
  previous event hash. Periodic signed export is the recovery/archive boundary.
- Encrypt direct PII at rest at field level using the deployment secret-management
  system. Keep only pseudonymous HMAC identifiers in analytics; raw email, phone,
  and address never enter reports, logs, or LLM prompts.
- Audit `api/`, `services/`, `docker-compose*.yml`, and `.env.example` for
  non-None secret defaults without reading secret values. Missing production
  secrets fail closed at startup.
- Add PII minimization, masking, 30-day default retention after delivery, export,
  and customer-requested deletion procedures.

### Pilot restrictions and defense in depth

Pilot mode is read-only. It cannot create orders, refund, payout, charge, change
live prices, launch campaigns, or message customers. Enforcement occurs at three
layers: API routes reject unsafe operations; services reject them again for
internal/worker calls; and the database transaction uses a read-only role or
read-only transaction so a bypass cannot write. Tests cover all three layers.

Customer credentials are never requested in Stage 1. Stage 2 may request only
these enumerated read scopes: `shopify.orders.read`, `shopify.products.read`,
`shopify.inventory.read`, and `shopify.shipping.read`. No `read_all` scope exists.

Stage 3 has an explicit action allowlist: `shopify.product_price_draft`,
`shopify.market_config_draft`, and `shopify.campaign_draft`. It excludes order
creation, refunds, payouts, payment charges, customer messaging, price publish,
and campaign publish. Each action has a one-time nonce and 24-hour expiry.

### Operational trust

- Separate fact, assumption, and recommendation in every report.
- Display source and freshness beside every material metric.
- Require a `tenant_owner` or designated `analyst` approval for read-only reports;
  approval expires after seven days.
- Require a two-person approval for Stage 3: `tenant_owner` plus
  `graxia_operator`; neither role may self-approve. Write approval expires after
  24 hours.
- Record `recommendation.created`, `approval.requested`, `approval.granted`,
  `approval.expired`, `action.completed`, `action.rejected`, and
  `action.rolled_back` audit events.
- Provide an export and deletion path.
- Fail closed: no data means no recommendation; stale data means warning and no
  go decision.
- Never claim attributable revenue without a measured baseline and comparison.

## 5. Validation plan

Validation is evidence collection, not a sales assumption. External outreach,
public posting, and customer data access require separate explicit approval.

### Sequence

1. Analyze 50 public Shopify merchant signals without restricted scraping.
2. Map 10 relevant agencies and their service gaps.
3. Conduct 10 approved interviews.
4. Offer 3 approved paid diagnostics.
5. Run 1 approved pilot.

### Pass criteria

- At least 6 of 10 interviews describe the same painful decision problem.
- At least 3 merchants pay for the diagnostic.
- At least 1 converts to the pilot.
- Delivery stays within the bounded scope and target hours.
- At least one recommendation is accepted because evidence changed a decision.
- Every experiment has an immutable pre-experiment baseline snapshot, a defined
  cohort, a primary metric, and an idempotent attribution key.
- No security, privacy, or compliance gate is bypassed.

Attribution uses a control/holdout comparison where traffic permits. If no valid
control exists, use a labeled pre/post comparison and do not claim causal lift.
Primary metrics are contribution per order and net contribution per day;
conversion, CAC, and return rate are secondary metrics. Attribution events use
`tenant_id + experiment_id + external_order_id + event_type` as a unique key,
where `event_type` is one of: `order.created`, `order.paid`, `order.refunded`,
`order.fulfilled`, `order.partial_return`, `order.full_return`. An attribution
record MUST also carry `event_observed_at` (UTC) and `event_received_at` (UTC)
so late-arriving events are detectable. Late events whose `event_observed_at`
falls inside the active experiment window but whose `event_received_at` is
later than 7 days MUST be flagged as `late_attribution` and excluded from
primary metrics; they MAY be included only in a separate `late_attribution`
section of the report. The system MUST reject duplicate attribution keys
with `attribution_duplicate` and emit `attribution.rejected` audit event.

Track the pricing hypotheses in `HypothesisRecord`. Fully loaded direct delivery
cost includes labor hours at the internal cost rate, LLM/provider cost, and
allocated infrastructure. After three paid diagnostics, continue only if the
target gross margin is at least 60%; if it is below 50% or median direct cost is
above 50% of price, reduce scope, raise price, or stop the offer.

### Kill or revise criteria

- Merchants will discuss the problem but will not pay.
- Required data is unavailable or too unreliable.
- Singapore economics are unprofitable for the selected category.
- Delivery requires bespoke consulting that cannot become a playbook.
- Payment, tax, privacy, or provider obligations remain unresolved.

## 6. Roadmap

### Phase 0 — Design and safety

Approve this design, freeze data contracts, and define the security gate. No
production changes or external actions.

### Phase 1 — Internal proof

Use synthetic fixtures and existing Revenue OS calculations to generate a complete
sample evidence pack. Measure correctness, traceability, and report turnaround.

### Phase 2 — Paid diagnostic

Use manual CSV intake only. Validate willingness to pay, assumptions, data quality,
and delivery hours. Store no unnecessary customer PII.

### Phase 3 — Read-only pilot

After security gates pass, add narrowly scoped Shopify read-only access and repeat
the diagnostic workflow. Add scheduled reports only after idempotency and tenant
isolation are verified.

### Phase 4 — Distribution

Package the playbook for agencies. Build a public app only when the workflow,
metrics, support model, and security controls are stable across multiple pilots.

## 7. Acceptance criteria

The design is ready for implementation planning when:

- the canonical data contract is written;
- every metric has a source and assumption policy;
- the hypothesis ledger tracks every material commercial and operational
  assumption, its test, threshold, owner, and current evidence;
- Stage 0 synthetic fixtures produce a reproducible report;
- security gates have runnable tests;
- pilot permissions are read-only by construction;
- UTC timestamps and ISO 4217 currency handling are enforced;
- direct PII is field-encrypted at rest and excluded from reports/logs/LLM input;
- StageGate promotion is checked by API, service, worker, CI, and deployment;
- pricing and validation hypotheses are explicitly tracked;
- no live credentials or customer data are required for the first vertical slice.

## 8. Hard-rule alignment

| Rule | Design requirement |
|---|---|
| HR_03 | Import and snapshot idempotency keys are mandatory before persistence |
| HR_04 | Every financial ledger/event row is append-only; no update/delete path |
| HR_05 | HMAC/signature verification plus signed-payload E2E tests |
| HR_10 | Financial mutations require audit event and ledger path |
| HR_15 | Direct PII uses field-level encryption at rest; analytics uses HMAC IDs |
| HR_18 | Baseline and attribution event keys are unique and idempotent |
| HR_22 | Staging/production auth is mandatory and fails closed |
| HR_25 | All timestamps are timezone-aware UTC; currency is explicit ISO 4217 |

The implementation plan must map each row to a runnable test and a named
file/module. A failed rule blocks stage promotion.

## 9. Known facts and uncertainty

Shopify’s official documentation supports Markets capabilities including markets,
pricing, catalogs, domains, and localization. Singapore appears in Shopify
Payments’ supported-country documentation; Thailand and Malaysia require provider
verification at implementation time. These are platform facts, not proof of
merchant demand.

Thailand VAT applicability, payment-provider terms, privacy obligations, and
cross-border tax treatment require qualified local review before charging or
handling live customer data.

Demand, pricing, CAC, and the best merchant category remain hypotheses until the
validation plan produces evidence.
