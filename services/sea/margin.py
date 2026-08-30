"""
Margin service — wraps core/sea/metrics.py with a thin DB boundary.

Phase 0: this service is a pass-through. Phase 1 will add:
  - reads OrderSnapshots + ProductSnapshots + CostAssumptions from the DB
  - merges them into a MetricInput
  - persists the resulting MetricSet
  - emits pricing.margin_computed
"""
from __future__ import annotations

from core.sea.metrics import MetricInput, compute
from schemas_pkg.sea_proof_to_profit import MetricSet


def compute_margin(inp: MetricInput) -> MetricSet:
    """Thin wrapper. Same input → same output (byte-equivalent per spec L143-145)."""
    return compute(inp)
