"""
Graxia SEA Proof-to-Profit — core/sea/ package

Pure-Python domain primitives: idempotency, currency, freshness, metrics,
attribution, customer HMAC, and the StageGate domain object. No DB, no LLM,
no IO. Imported by services/sea/ and tests/.

Each module is independently testable and follows the spec exactly:
  docs/superpowers/specs/2026-08-30-graxia-sea-proof-to-profit-design.md
"""
