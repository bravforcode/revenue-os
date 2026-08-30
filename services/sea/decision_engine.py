"""
services/sea/decision_engine.py — margin + break-even + kill decision.

Phase 1 scope (spec L129-145, L327-331):
  - Load OrderSnapshot + ProductSnapshot from intake.
  - Compute MetricSet (deterministic) per order.
  - Aggregate to per-tenant decision:
      GO / PAUSE / GATHER_DATA / BLOCKED
  - Apply kill-switch from services/sea/pricing.py when >= 3 delivered.

The decision is the SINGLE output of Phase 1; the report writer reads it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Mapping, Sequence

try:
    from revenue_os.core.sea.metrics import MetricInput, compute, unit_cost
    from revenue_os.core.sea.fx_fixtures import lookup as fx_lookup
    from revenue_os.core.sea.freshness import check as freshness_check
    from revenue_os.schemas_pkg.sea_proof_to_profit import (
        Decision,
        MetricSet,
        OrderSnapshot,
        ProductSnapshot,
        ReportingConfig,
    )
    from revenue_os.services.sea.pricing import review_pricing
except Exception:
    from core.sea.metrics import MetricInput, compute, unit_cost
    from core.sea.fx_fixtures import lookup as fx_lookup
    from core.sea.freshness import check as freshness_check
    from schemas_pkg.sea_proof_to_profit import (
        Decision,
        MetricSet,
        OrderSnapshot,
        ProductSnapshot,
        ReportingConfig,
    )
    from services.sea.pricing import review_pricing


@dataclass(frozen=True)
class TenantDecision:
    """Output of the decision engine for one tenant. Includes the per-order
    metric set + the aggregated decision + warnings."""
    tenant_id: str
    decision: Decision
    metric_set: MetricSet | None
    fresh_source_count: int
    stale_sources: tuple[str, ...] = ()
    blocked_reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    pricing_action: str = ""
    pricing_reason: str = ""


def _per_order_metric(
    order: OrderSnapshot,
    fx_to_reporting: Decimal,
) -> MetricInput:
    """Build a MetricInput for a single order, applying FX if needed."""
    is_native = order.source_currency == "THB"
    items = (
        (
            Decimal("1"),
            unit_cost(
                cogs=order.cogs,
                allocated_freight=Decimal("0"),
                allocated_duty=Decimal("0"),
                nonrecoverable_import_tax=Decimal("0"),
            ),
        ),
    )
    if is_native:
        landed_unit_cost_native = order.cogs
        item_subtotal_native = order.item_subtotal
        cogs_native = order.cogs
        payment_fee_native = order.payment_fee
        shipping_native = order.shipping_charged
        discounts_native = order.discounts
        refunds_native = order.refunds
        tax_native = order.tax
    else:
        # Convert each component via pinned FX.
        landed_unit_cost_native = order.cogs * fx_to_reporting
        item_subtotal_native = order.item_subtotal * fx_to_reporting
        cogs_native = order.cogs * fx_to_reporting
        payment_fee_native = order.payment_fee * fx_to_reporting
        shipping_native = order.shipping_charged * fx_to_reporting
        discounts_native = order.discounts * fx_to_reporting
        refunds_native = order.refunds * fx_to_reporting
        tax_native = order.tax * fx_to_reporting
    # Use item_subtotal net of discounts + shipping + tax as net_collected.
    net_collected = (
        item_subtotal_native - discounts_native + shipping_native + tax_native
    )
    # Variable ad cost is not in OrderSnapshot for Phase 1; set to 0.
    variable_ad_cost = Decimal("0")
    # Default return assumptions for synthetic: 8% return rate, no leakage
    # data. The report can override these in Phase 2+ when CostAssumption
    # snapshots are added.
    return_rate = Decimal("0.08")
    return MetricInput(
        reporting_currency="THB",
        items=items,
        order_shipping_cost=Decimal("0"),
        packaging_cost=Decimal("0"),
        payment_rate=Decimal("0.029"),
        payment_fixed_fee=Decimal("2.50"),
        amount_collected=item_subtotal_native,
        return_rate=return_rate,
        reverse_shipping=Decimal("30"),
        restock_loss=Decimal("20"),
        refund_leakage=Decimal("5"),
        net_collected=net_collected,
        variable_ad_cost=variable_ad_cost,
        contribution_before_ad_cost=net_collected - cogs_native,
        attributed_order_count=1,
        computed_at=datetime.now(tz=timezone.utc),
    )


def decide(
    orders: Sequence[OrderSnapshot],
    products: Sequence[ProductSnapshot],
    cfg: ReportingConfig,
    now: datetime | None = None,
) -> TenantDecision:
    """Decide for a single tenant. Returns the TenantDecision.

    Freshness: each order is checked against the orders 24h threshold.
    A synthetic fixture observed 7 days ago will be stale; the report will
    still produce output, but Decision will be GATHER_DATA (not GO) and a
    warning will name the stale source.
    """
    if now is None:
        now = datetime.now(tz=timezone.utc)
    if not orders:
        return TenantDecision(
            tenant_id="(none)",
            decision=Decision.BLOCKED,
            metric_set=None,
            fresh_source_count=0,
            blocked_reasons=("no_orders",),
        )

    tenant_id = orders[0].tenant_id

    # Check FX availability for the first order's currency -> reporting.
    try:
        fx_rate = fx_lookup(orders[0].source_currency, cfg.reporting_currency)
    except KeyError as exc:
        return TenantDecision(
            tenant_id=tenant_id,
            decision=Decision.BLOCKED,
            metric_set=None,
            fresh_source_count=0,
            blocked_reasons=(f"missing_fx:{exc}",),
        )

    # Check freshness: each order's observed_at vs now.
    stale_sources: list[str] = []
    for o in orders:
        report = freshness_check("orders", o.occurred_at, now, blocked_metrics=())
        if report.is_stale:
            stale_sources.append(
                f"orders:{o.external_order_key}:{report.age_hours:.1f}h"
            )

    # Compute a single representative MetricSet for the tenant.
    # For Phase 1 we use the first order; the report renders the full
    # per-order breakdown.
    metric_set = compute(_per_order_metric(orders[0], fx_rate))

    # Apply kill-switch if >= 3 delivered (pricing review).
    pricing_action = ""
    pricing_reason = ""
    if len(orders) >= 3:
        # Build cost/price pairs from the first 3 orders' net_collected.
        # This is a stand-in until CostAssumption snapshots are added.
        delivered = []
        for o in orders[:3]:
            cost = o.cogs + o.payment_fee
            price = o.item_subtotal - o.discounts
            if price > 0:
                delivered.append((cost * fx_rate, price * fx_rate))
        if len(delivered) >= 3:
            pd = review_pricing(delivered)
            pricing_action = pd.action
            pricing_reason = pd.reason

    # Resolve decision.
    if pricing_action == "stop":
        return TenantDecision(
            tenant_id=tenant_id,
            decision=Decision.PAUSE,
            metric_set=metric_set,
            fresh_source_count=len(orders) - len(stale_sources),
            stale_sources=tuple(stale_sources),
            blocked_reasons=(),
            warnings=("kill_switch_active",) if stale_sources else (),
            pricing_action=pricing_action,
            pricing_reason=pricing_reason,
        )
    if stale_sources:
        return TenantDecision(
            tenant_id=tenant_id,
            decision=Decision.GATHER_DATA,
            metric_set=metric_set,
            fresh_source_count=len(orders) - len(stale_sources),
            stale_sources=tuple(stale_sources),
            blocked_reasons=("stale_data",),
            warnings=tuple(f"stale_source:{s}" for s in stale_sources),
            pricing_action=pricing_action,
            pricing_reason=pricing_reason,
        )
    return TenantDecision(
        tenant_id=tenant_id,
        decision=Decision.GO,
        metric_set=metric_set,
        fresh_source_count=len(orders) - len(stale_sources),
        stale_sources=tuple(stale_sources),
        pricing_action=pricing_action,
        pricing_reason=pricing_reason,
    )
