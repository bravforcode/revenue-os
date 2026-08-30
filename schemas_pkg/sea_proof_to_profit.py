"""
Graxia SEA Proof-to-Profit — Canonical Pydantic v2 Schemas

Pure-Pydantic data contracts. No DB, no LLM, no IO. Imported by services/sea,
core/sea, and tests. JSON Schema is published via model_json_schema() so the
spec data contract is enforceable from outside Python.

Conventions:
- All timestamps are timezone-aware UTC (HR_25).
- All monetary values carry an ISO 4217 currency code (HR_25).
- Pseudonymous HMAC identifiers, never raw PII (HR_15).
- Idempotency keys are explicit fields; same content + same key = idempotent
  (HR_03); different content + same key = idempotency_collision (spec L241-247).
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Optional, List, Dict, Any
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


# ─── Attribution event_type enum (spec L342) ────────────────────────────────
class AttributionEventType(str, Enum):
    """Spec L342: six event types; anything else is rejected."""
    ORDER_CREATED = "order.created"
    ORDER_PAID = "order.paid"
    ORDER_REFUNDED = "order.refunded"
    ORDER_FULFILLED = "order.fulfilled"
    ORDER_PARTIAL_RETURN = "order.partial_return"
    ORDER_FULL_RETURN = "order.full_return"


# ─── Stage gate stage enum (spec L172-178) ──────────────────────────────────
class StageNumber(int, Enum):
    STAGE_0 = 0  # synthetic/sample — internal dogfood
    STAGE_1 = 1  # CSV/manual — first paid diagnostics
    STAGE_2 = 2  # Shopify read-only — repeatable pilot
    STAGE_3 = 3  # explicit approved write scopes — selected experiments
    STAGE_4 = 4  # public app/agency — scale


# ─── 1. OrderSnapshot (spec L208-210) ──────────────────────────────────────
class OrderSnapshot(BaseModel):
    """A canonicalized order row, currency-explicit, UTC, idempotency-keyed."""
    model_config = ConfigDict(from_attributes=True, frozen=True)

    tenant_id: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=64)
    external_order_key: str = Field(min_length=1, max_length=128)
    occurred_at: datetime  # UTC, tz-aware (HR_25)
    source_currency: str = Field(min_length=3, max_length=3)  # ISO 4217
    item_subtotal: Decimal
    discounts: Decimal = Decimal("0")
    refunds: Decimal = Decimal("0")
    shipping_charged: Decimal = Decimal("0")
    tax: Decimal = Decimal("0")
    cogs: Decimal = Decimal("0")
    payment_fee: Decimal = Decimal("0")
    destination_country: str = Field(min_length=2, max_length=2)  # ISO 3166-1 alpha-2
    item_quantities: List[Decimal] = Field(default_factory=list)
    # idempotency key = tenant_id + source + external_order_key + source_version
    source_version: str = Field(default="v1", min_length=1, max_length=16)

    @field_validator("occurred_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("occurred_at must be timezone-aware (HR_25)")
        if v.utcoffset().total_seconds() != 0:
            raise ValueError("occurred_at must be UTC (HR_25)")
        return v

    @field_validator("source_currency")
    @classmethod
    def _iso4217(cls, v: str) -> str:
        if not v.isalpha() or not v.isupper() or len(v) != 3:
            raise ValueError(f"source_currency must be ISO 4217 alpha-3, got {v!r}")
        return v

    def idempotency_key(self) -> str:
        """HR_03: snapshot rows require tenant_id + source_system + external_key + source_version."""
        return f"{self.tenant_id}|{self.source}|{self.external_order_key}|{self.source_version}"


# ─── 2. ProductSnapshot (spec L211-212) ────────────────────────────────────
class ProductSnapshot(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    tenant_id: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=64)
    external_product_key: str = Field(min_length=1, max_length=128)
    observed_at: datetime  # UTC
    source_currency: str = Field(min_length=3, max_length=3)
    price: Decimal
    cogs: Decimal
    active_market_flags: List[str] = Field(default_factory=list)
    source_version: str = Field(default="v1", min_length=1, max_length=16)

    @field_validator("observed_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware (HR_25)")
        if v.utcoffset().total_seconds() != 0:
            raise ValueError("observed_at must be UTC (HR_25)")
        return v

    def idempotency_key(self) -> str:
        return f"{self.tenant_id}|{self.source}|{self.external_product_key}|{self.source_version}"


# ─── 3. CustomerAggregate (spec L213-214) ───────────────────────────────────
class CustomerAggregate(BaseModel):
    """Pseudonymous only. No raw email/phone/address (HR_15, spec L213-214)."""
    model_config = ConfigDict(from_attributes=True, frozen=True)

    tenant_id: str = Field(min_length=1, max_length=64)
    pseudonymous_customer_hmac: str = Field(min_length=64, max_length=128)
    period_start: datetime  # UTC
    period_end: datetime    # UTC
    order_count: int = Field(ge=0)
    net_revenue: Decimal
    return_count: int = Field(ge=0)
    key_version: str = Field(default="v1", min_length=1, max_length=16)

    @field_validator("period_start", "period_end")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("period timestamps must be timezone-aware (HR_25)")
        if v.utcoffset().total_seconds() != 0:
            raise ValueError("period timestamps must be UTC (HR_25)")
        return v


# ─── 4. MarketScenario (spec L215-216) ──────────────────────────────────────
class MarketScenario(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    market_code: str = Field(min_length=2, max_length=8)  # e.g. "SG", "TH"
    currency: str = Field(min_length=3, max_length=3)
    observed_at: datetime  # UTC
    fx_source: str = Field(min_length=1, max_length=64)
    fx_rate_to_reporting: Decimal
    shipping_assumptions: Dict[str, Any] = Field(default_factory=dict)
    payment_assumptions: Dict[str, Any] = Field(default_factory=dict)
    tax_assumptions: Dict[str, Any] = Field(default_factory=dict)
    confidence: Decimal = Field(ge=0, le=1)


# ─── 5. CostAssumption (spec L217-218) ──────────────────────────────────────
class CostAssumption(BaseModel):
    model_config = ConfigDict(from_attributes=True, frozen=True)

    name: str = Field(min_length=1, max_length=128)
    value: Decimal
    currency: str = Field(min_length=3, max_length=3)
    source: str = Field(min_length=1, max_length=128)
    effective_at: datetime  # UTC
    expiry_at: datetime     # UTC
    confidence: Decimal = Field(ge=0, le=1)
    owner: str = Field(min_length=1, max_length=64)

    @field_validator("effective_at", "expiry_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("timestamps must be timezone-aware (HR_25)")
        if v.utcoffset().total_seconds() != 0:
            raise ValueError("timestamps must be UTC (HR_25)")
        return v


# ─── 6. EvidenceRecord (spec L219-220) ──────────────────────────────────────
class EvidenceRecord(BaseModel):
    """Every metric stores source, observed time, confidence, assumption flag."""
    model_config = ConfigDict(from_attributes=True, frozen=True)

    source: str = Field(min_length=1, max_length=128)
    source_checksum: str = Field(min_length=64, max_length=128)  # SHA-256 hex
    observed_at: datetime  # UTC
    metric_key: str = Field(min_length=1, max_length=128)
    value: Decimal
    confidence: Decimal = Field(ge=0, le=1)
    is_assumption: bool = False
    provenance: str = Field(min_length=1, max_length=256)

    @field_validator("observed_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("observed_at must be timezone-aware (HR_25)")
        if v.utcoffset().total_seconds() != 0:
            raise ValueError("observed_at must be UTC (HR_25)")
        return v


# ─── 7. HypothesisRecord (spec L221-222, L375-376) ─────────────────────────
class HypothesisRecord(BaseModel):
    """Every material commercial/operational assumption gets tracked here."""
    model_config = ConfigDict(from_attributes=True, frozen=True)

    claim: str = Field(min_length=1, max_length=512)
    prior: Decimal
    test: str = Field(min_length=1, max_length=512)
    metric_key: str = Field(min_length=1, max_length=128)
    pass_threshold: Decimal
    owner: str = Field(min_length=1, max_length=64)
    status: str = Field(default="open")  # open | pass | fail | revise
    opened_at: datetime  # UTC
    closed_at: Optional[datetime] = None  # UTC
    evidence_refs: List[str] = Field(default_factory=list)


# ─── Reporting container (spec L122-125) ────────────────────────────────────
class ReportingConfig(BaseModel):
    """Specifies the reporting currency and FX policy for a diagnostic run."""
    model_config = ConfigDict(from_attributes=True, frozen=True)

    reporting_currency: str = Field(min_length=3, max_length=3)
    fx_source: str = Field(min_length=1, max_length=64)
    fx_max_age_hours: int = Field(default=24, ge=1, le=168)
    missing_fx_policy: str = Field(default="block_go")  # block_go | allow_with_warning

    @field_validator("reporting_currency")
    @classmethod
    def _iso4217(cls, v: str) -> str:
        if not v.isalpha() or not v.isupper() or len(v) != 3:
            raise ValueError(f"reporting_currency must be ISO 4217 alpha-3, got {v!r}")
        return v


class MetricSet(BaseModel):
    """Output of core/sea/metrics.py — deterministic, byte-equivalent."""
    model_config = ConfigDict(from_attributes=True)

    reporting_currency: str
    landed_unit_cost: Decimal
    landed_order_cost: Decimal
    payment_fee: Decimal
    expected_return_cost: Decimal
    contribution: Decimal
    break_even_cac: Optional[Decimal] = None  # None when attributed_order_count == 0
    computed_at: datetime  # UTC
    input_fingerprint: str  # SHA-256 of canonical input; tests use for byte-equivalence

    @field_validator("computed_at")
    @classmethod
    def _utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("computed_at must be timezone-aware (HR_25)")
        if v.utcoffset().total_seconds() != 0:
            raise ValueError("computed_at must be UTC (HR_25)")
        return v


class Decision(str, Enum):
    GO = "go"
    PAUSE = "pause"
    GATHER_DATA = "gather_data"
    BLOCKED = "blocked"  # missing/stale data, missing FX, etc.
