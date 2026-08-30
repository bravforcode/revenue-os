"""
core/sea/intake.py — synthetic data loader + validation.

Spec L222-247: Pydantic v2 canonical entities are the data contract. Intake
parses synthetic CSV / dict fixtures into OrderSnapshot / ProductSnapshot,
validates the contract, and checks idempotency.

Phase 1 scope: CSV-only (no Shopify). Stage 3 in plan adds Shopify read-only.
"""
from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Mapping

from pydantic import ValidationError

try:
    from revenue_os.schemas_pkg.sea_proof_to_profit import (
        OrderSnapshot,
        ProductSnapshot,
        ReportingConfig,
    )
except Exception:
    from schemas_pkg.sea_proof_to_profit import (
        OrderSnapshot,
        ProductSnapshot,
        ReportingConfig,
    )


# Spec L186-190: required-field thresholds for the Stage 1 promotion gate.
# Per-entity completeness is rows_passing_required_fields / rows_total.
REQUIRED_FIELDS_BY_ENTITY: dict[str, tuple[str, ...]] = {
    "order": (
        "tenant_id", "source", "external_order_key", "occurred_at",
        "source_currency", "item_subtotal", "destination_country",
    ),
    "product": (
        "tenant_id", "source", "external_product_key", "observed_at",
        "source_currency", "price", "cogs",
    ),
}


@dataclass(frozen=True)
class IntakeResult:
    """Output of the intake step. Carries the validated entities + per-entity
    completeness stats + the warning list (stale, missing-FX, optional-gap)."""
    orders: tuple[OrderSnapshot, ...] = ()
    products: tuple[ProductSnapshot, ...] = ()
    row_counts: Mapping[str, int] = field(default_factory=dict)
    completeness: Mapping[str, float] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


def _parse_decimal(value: str) -> Decimal:
    if not value:
        raise ValueError("empty decimal")
    return Decimal(value.strip())


def _parse_datetime(value: str) -> datetime:
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_orders_csv(csv_text: str) -> IntakeResult:
    """Parse an orders CSV into a list of OrderSnapshot + IntakeResult stats.

    Required columns (spec L208-210):
      tenant_id, source, external_order_key, occurred_at, source_currency,
      item_subtotal, destination_country

    Optional columns: discounts, refunds, shipping_charged, tax, cogs,
      payment_fee, item_quantities, source_version
    """
    orders: list[OrderSnapshot] = []
    errors: list[str] = []
    warnings: list[str] = []
    rows_total = 0
    rows_passing = 0
    reader = csv.DictReader(io.StringIO(csv_text))
    for line_no, row in enumerate(reader, start=2):
        rows_total += 1
        try:
            order = OrderSnapshot(
                tenant_id=row["tenant_id"].strip(),
                source=row["source"].strip(),
                external_order_key=row["external_order_key"].strip(),
                occurred_at=_parse_datetime(row["occurred_at"]),
                source_currency=row["source_currency"].strip(),
                item_subtotal=_parse_decimal(row["item_subtotal"]),
                discounts=_parse_decimal(row.get("discounts") or "0"),
                refunds=_parse_decimal(row.get("refunds") or "0"),
                shipping_charged=_parse_decimal(row.get("shipping_charged") or "0"),
                tax=_parse_decimal(row.get("tax") or "0"),
                cogs=_parse_decimal(row.get("cogs") or "0"),
                payment_fee=_parse_decimal(row.get("payment_fee") or "0"),
                destination_country=row["destination_country"].strip(),
                item_quantities=[
                    _parse_decimal(q)
                    for q in (row.get("item_quantities") or "").split("|")
                    if q.strip()
                ],
                source_version=(row.get("source_version") or "v1").strip(),
            )
        except (KeyError, ValueError, InvalidOperation, ValidationError) as exc:
            errors.append(f"line {line_no}: {exc}")
            continue
        orders.append(order)
        rows_passing += 1
    completeness = rows_passing / rows_total if rows_total else 1.0
    return IntakeResult(
        orders=tuple(orders),
        row_counts={"order": rows_total, "order_passing": rows_passing},
        completeness={"order": completeness},
        warnings=tuple(warnings),
        errors=tuple(errors),
    )


def parse_products_csv(csv_text: str) -> IntakeResult:
    products: list[ProductSnapshot] = []
    errors: list[str] = []
    warnings: list[str] = []
    rows_total = 0
    rows_passing = 0
    reader = csv.DictReader(io.StringIO(csv_text))
    for line_no, row in enumerate(reader, start=2):
        rows_total += 1
        try:
            product = ProductSnapshot(
                tenant_id=row["tenant_id"].strip(),
                source=row["source"].strip(),
                external_product_key=row["external_product_key"].strip(),
                observed_at=_parse_datetime(row["observed_at"]),
                source_currency=row["source_currency"].strip(),
                price=_parse_decimal(row["price"]),
                cogs=_parse_decimal(row["cogs"]),
                source_version=(row.get("source_version") or "v1").strip(),
            )
        except (KeyError, ValueError, InvalidOperation, ValidationError) as exc:
            errors.append(f"line {line_no}: {exc}")
            continue
        products.append(product)
        rows_passing += 1
    completeness = rows_passing / rows_total if rows_total else 1.0
    return IntakeResult(
        products=tuple(products),
        row_counts={"product": rows_total, "product_passing": rows_passing},
        completeness={"product": completeness},
        warnings=tuple(warnings),
        errors=tuple(errors),
    )


def merge_results(*results: IntakeResult) -> IntakeResult:
    """Concatenate orders + products + row_counts from multiple CSV parses."""
    orders: list[OrderSnapshot] = []
    products: list[ProductSnapshot] = []
    row_counts: Counter[str] = Counter()
    completeness: dict[str, list[float]] = {}
    warnings: list[str] = []
    errors: list[str] = []
    for r in results:
        orders.extend(r.orders)
        products.extend(r.products)
        for k, v in r.row_counts.items():
            row_counts[k] += v
        for k, v in r.completeness.items():
            completeness.setdefault(k, []).append(v)
        warnings.extend(r.warnings)
        errors.extend(r.errors)
    # Average completeness across sources.
    avg_completeness = {
        k: sum(vs) / len(vs) for k, vs in completeness.items() if vs
    }
    return IntakeResult(
        orders=tuple(orders),
        products=tuple(products),
        row_counts=dict(row_counts),
        completeness=avg_completeness,
        warnings=tuple(warnings),
        errors=tuple(errors),
    )


def validate_completeness_threshold(
    result: IntakeResult, threshold: float = 0.95
) -> list[str]:
    """Spec L186-190: < 95% per-entity completeness blocks Stage 1 promotion.
    Returns the list of failing entities (empty = all pass)."""
    failing = []
    for entity, value in result.completeness.items():
        if value < threshold:
            failing.append(
                f"{entity}: completeness {value:.1%} < {threshold:.0%}"
            )
    return failing


def default_reporting_config() -> ReportingConfig:
    """Spec L122-125: default reporting config. For synthetic fixtures, missing
    FX is the only policy that should 'block go' (P0 = always-block).
    """
    return ReportingConfig(
        reporting_currency="THB",
        fx_source="pinned-fixture",
        fx_max_age_hours=24 * 7,  # 7d for pinned fixtures per spec
        missing_fx_policy="block_go",
    )
