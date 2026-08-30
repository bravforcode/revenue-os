"""
services/sea/report.py — CSV + JSON output for the internal proof report.

Spec L122-125, L177-182:
  - PDF/CSV/JSON without lock-in.
  - Separates fact / assumption / recommendation.
  - Names sources + freshness.
  - Stale sources block metrics; the report shows which.

Phase 1 ships CSV + JSON. PDF deferred to Phase 2 (decision pending).
"""
from __future__ import annotations

import csv
import io
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Mapping, Sequence

try:
    from revenue_os.schemas_pkg.sea_proof_to_profit import (
        Decision,
        MetricSet,
        ReportingConfig,
    )
    from revenue_os.services.sea.decision_engine import TenantDecision
    from revenue_os.core.sea.intake import IntakeResult
except Exception:
    from schemas_pkg.sea_proof_to_profit import (
        Decision,
        MetricSet,
        ReportingConfig,
    )
    from services.sea.decision_engine import TenantDecision
    from core.sea.intake import IntakeResult


@dataclass(frozen=True)
class Report:
    """Schema-validated internal-proof report. Every report carries:
    - meta: tenant, decision, generated_at (UTC), reporting_currency
    - fact: MetricSet + row_counts (sourced from validated entities)
    - assumption: pricing_action + reason (sourced from heuristic; flagged)
    - recommendation: Decision + rationale
    - stale_sources: list of named stale source signals
    - warnings: free-form warning strings
    """
    schema_version: str
    tenant_id: str
    decision: str  # Decision enum value
    generated_at: str  # UTC ISO
    reporting_currency: str
    fact: dict
    assumption: dict
    recommendation: dict
    stale_sources: list
    warnings: list
    metric_set: dict | None

    SCHEMA_VERSION = "sea-proof-to-profit/1"

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "tenant_id": self.tenant_id,
            "decision": self.decision,
            "generated_at": self.generated_at,
            "reporting_currency": self.reporting_currency,
            "fact": self.fact,
            "assumption": self.assumption,
            "recommendation": self.recommendation,
            "stale_sources": list(self.stale_sources),
            "warnings": list(self.warnings),
            "metric_set": self.metric_set,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=_json_default)

    def to_csv(self) -> str:
        """Render the report as a single CSV row with flattened keys.
        CSV is the long-form export; multi-row CSV (one row per metric) is
        Phase 2's job."""
        buf = io.StringIO()
        writer = csv.writer(buf)
        flat = _flatten(self.to_dict())
        writer.writerow(flat.keys())
        writer.writerow(flat.values())
        return buf.getvalue()

    @classmethod
    def from_decision(
        cls,
        decision: TenantDecision,
        intake: IntakeResult,
        cfg: ReportingConfig,
    ) -> "Report":
        ms = decision.metric_set
        fact: dict = {
            "row_counts": dict(intake.row_counts),
            "completeness": dict(intake.completeness),
        }
        if ms is not None:
            fact["metric_set"] = asdict(ms) if hasattr(ms, "__dataclass_fields__") else {
                "reporting_currency": ms.reporting_currency,
                "landed_unit_cost": str(ms.landed_unit_cost),
                "landed_order_cost": str(ms.landed_order_cost),
                "payment_fee": str(ms.payment_fee),
                "expected_return_cost": str(ms.expected_return_cost),
                "contribution": str(ms.contribution),
                "break_even_cac": str(ms.break_even_cac) if ms.break_even_cac is not None else None,
                "input_fingerprint": ms.input_fingerprint,
            }
        return cls(
            schema_version=cls.SCHEMA_VERSION,
            tenant_id=decision.tenant_id,
            decision=decision.decision.value,
            generated_at=datetime.now(tz=timezone.utc).isoformat(),
            reporting_currency=cfg.reporting_currency,
            fact=fact,
            assumption={
                "pricing_action": decision.pricing_action,
                "pricing_reason": decision.pricing_reason,
            },
            recommendation={
                "decision": decision.decision.value,
                "rationale": _rationale(decision),
            },
            stale_sources=list(decision.stale_sources),
            warnings=list(decision.warnings),
            metric_set=fact.get("metric_set"),
        )


def _rationale(decision: TenantDecision) -> str:
    parts: list[str] = []
    if decision.decision == Decision.GO:
        parts.append("All sources fresh; FX available; pricing not in kill zone.")
    elif decision.decision == Decision.GATHER_DATA:
        parts.append("Stale source(s) present; cannot produce a current recommendation.")
        parts.extend(decision.stale_sources)
    elif decision.decision == Decision.PAUSE:
        parts.append("Pricing kill-switch active; reduce scope, raise price, or stop.")
        parts.append(decision.pricing_reason)
    elif decision.decision == Decision.BLOCKED:
        parts.append("Cannot compute: missing FX, no orders, or another precondition.")
        parts.extend(decision.blocked_reasons)
    return " | ".join(parts)


def _json_default(obj):
    if isinstance(obj, Decimal):
        return str(obj)
    if isinstance(obj, datetime):
        return obj.isoformat()
    if hasattr(obj, "to_dict"):
        return obj.to_dict()
    raise TypeError(f"non-serializable: {type(obj).__name__}")


def _flatten(d: dict, prefix: str = "") -> dict:
    flat: dict = {}
    for k, v in d.items():
        key = f"{prefix}{k}" if not prefix else f"{prefix}.{k}"
        if isinstance(v, dict):
            flat.update(_flatten(v, key))
        else:
            flat[key] = v
    return flat
