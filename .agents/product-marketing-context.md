# Product Marketing Context — Graxia SEA Proof-to-Profit

> One-page brief. Read before pricing, launch, copy, or sales decisions.

## Customer

- **Who**: SEA (Thailand + Indonesia) Shopify / TikTok Shop sellers doing **฿1M+ / year** (≈ USD 28k+) on a single platform, with **unhealthy margins or stale decision data** they don't trust.
- **Where they are now**: hiring an agency at ฿50k/mo for "ads management" that doesn't move the metrics, or self-running with Google Sheets + intuition, hitting a ceiling at ฿2–3M/yr.
- **Pain words they say**: "I don't know if my ad spend is actually profitable", "I'm scared to scale", "I keep getting surprised by chargebacks", "my supplier keeps changing prices", "I can't tell if my inventory is right".
- **Buying context**: owner-operator or 1–5 person team; ฿10–50k/mo for software is normal once they see a concrete ROI calculation; they self-serve research but want a human on a call before spending ฿100k+.

## Alternatives

| What they do today | Cost | What they get | Failure mode |
|---|---|---|---|
| Agency retainer (TFM, Anchanto, regional) | ฿30–80k/mo | Generic ad management | No margin visibility, vendor lock, no ownership of data |
| DIY Sheets + 4-hour weekly review | ฿0 + own time | Flexibility | Doesn't scale, founder burnout, errors compound |
| Bigger platforms (Shopline, EasyStore) | ฿10–20k/mo | Better store | Same diagnostic problem; just a prettier stack |
| **Graxia (this)** | **฿4.9k diagnostic → ฿29k pilot → ฿59k retainer** | **48h proof-to-profit report + decision (go/pause/gather/blocked) + 2-person approval for any write** | **Still requires honest data; we surface unknowns, never make up numbers** |

## v2 merchant execution add-on (unreleased beta)

Active Outreach adds permissioned prospect management, reviewed messages,
reply-driven follow-up controls and merchant deal tracking to the existing
decision layer. Price: THB 2,000/month, separate recurring subscription.
Merchant payment links remain merchant-owned; this is not payment processing
on their behalf. Provider access and a real paid design-partner proof are launch
gates. Do not claim automated customer acquisition, ROI, or live channel approval
from adapter tests.

## Value

- **Primary**: in 48h, the seller gets a paper-trail decision ("go / pause / gather_data / blocked") with a 2-person-approved write path for any catalog/price/campaign change. They either find ฿X to keep or save ฿X they were about to lose.
- **Secondary**: a 2-person approval audit chain (every write the operator or AI suggests requires TWO signers, with a SHA-256 chain that proves the data lineage).
- **Proof**: Phase 0–5 already shipped the engine (1175+ tests, `v1.1.0-phase7-plus` tag). Real customer case studies are the next deliverable.

## Pricing

| Tier | Price | What they get |
|---|---|---|
| Diagnostic | ฿4,900 | One proof-to-profit report: 24h order review + decision + recommendations |
| Pilot | ฿29,000/mo | 1 channel read-only + 1 write distribution per month + monthly margin check |
| Retainer | ฿59,000/mo | Monthly diagnostic + 4 follow-ups + quarterly quota reset + priority Slack + annual strategy review |

- **Annual discount**: 17% off (≈ 2 months free). Cheap, standard SaaS pattern; not a "discount" but a "yearly price".
- **Value metric**: per diagnostic (clear unit), then per month (recurring); not per seat (no team inflation).
- **Anchor**: middle tier highlighted on the pricing page. Retainer exists to handle the "I want ongoing, not one-off" objection but is genuinely only for 1–2 customers per year.

## Motion

- **Self-serve** through diagnostic; **sales-assisted** to pilot. The diagnostic IS the lead — they get a concrete answer before being asked to pay again.
- First 10 paying customers = direct outreach to design-partner cohort (NOT Product Hunt, NOT cold ads). Case studies from first 3 before opening self-serve pilot.
- Post-pilot: 80% of revenue is retainer (LTV 6–12 months; GRR target 90%).

## Anti-goals (do NOT promise)

- "We'll 10x your revenue" — we report, we don't manufacture.
- "100% accurate forecast" — we say "go / pause / gather_data / blocked" with explicit confidence and freshness.
- "No effort on your part" — diagnostic requires exporting orders; pilot requires reading the report.
- Multi-platform sync as a feature in pilot (Lazada/TikTok Shop wired but action cross-posting is Phase 8+).
- "AI will fix your margins" — AI is a co-pilot; 2-person approval is the governance.

## Competitive positioning (one-liner)

> "Your bookkeeping tells you what happened. Google Ads tells you what you spent. We tell you whether to spend more — and we prove it."

## Launch sequence (first 10 paying)

1. **Pre-launch (week 1)**: ship pricing page + waitlist (`POST /api/customers?source=waitlist`); DM 20 design partners; 3 case-study asks.
2. **Pre-launch (week 2)**: 10 diagnostics for design partners at ฿0 or ฿1k (gated, real data); convert 5 to pilot.
3. **Public launch (week 3)**: Product Hunt post + 3 case studies + email list + pricing page live.
4. **Steady state (week 4+)**: self-serve diagnostic, sales-assisted pilot, monthly case study.

## First-10-paying metrics

- 20 DMs → 10 diagnostics run → 5 pilots → 3 retainers
- Diagnostic: ฿4,900 × 15 = ฿73,500 MRR
- Pilot: ฿29,000 × 5 = ฿145,000 MRR
- Retainer: ฿59,000 × 3 = ฿177,000 MRR
- **Combined MRR at 3 months**: ~฿395k (~$11k USD)
