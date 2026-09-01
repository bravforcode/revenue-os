"""
Thai tax calculator for Payout+VAT Guard.
Evidence: billsos.com/freelance-tax-thailand, pwc.com/th/en/tax/assets/thai-tax/thai-tax-booklet-2024-25.pdf, peakaccount.com/blog/tax/gen-tax/tax-vat-benefits

Rules (per rd.go.th + PwC booklet 2024-25):
- WHT rates: services 3%, advertising 2%, rent 5%, transport 1%, professional 3%
- VAT: 7% standard, threshold 1.8M baht/year (register within 30 days)
- Foreign income remitted in same year = Thai taxable income (2024 rule)
- Penalty: 2-20% of tax owed + 1.5%/month interest if not registered at threshold
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

WHT_SERVICE = Decimal("0.03")
WHT_ADVERTISING = Decimal("0.02")
WHT_RENT = Decimal("0.05")
WHT_TRANSPORT = Decimal("0.01")
WHT_PROFESSIONAL = Decimal("0.03")

VAT_RATE = Decimal("0.07")
VAT_THRESHOLD_BAHT = Decimal("1800000")  # 1.8M


@dataclass
class TaxBreakdown:
    gross_cents: int
    currency: str
    wht_rate: Decimal
    wht_cents: int
    net_after_wht_cents: int
    vat_applicable: bool
    vat_cents: int
    note: str

    def to_dict(self) -> dict:
        return {
            "gross_cents": self.gross_cents,
            "currency": self.currency,
            "wht_rate": str(self.wht_rate),
            "wht_cents": self.wht_cents,
            "net_after_wht_cents": self.net_after_wht_cents,
            "vat_applicable": self.vat_applicable,
            "vat_cents": self.vat_cents,
            "note": self.note,
        }


def calc_wht_vat(
    gross_cents: int,
    currency: str = "THB",
    wht_rate: Decimal = WHT_SERVICE,
    buyer_is_company: bool = True,
    ytd_revenue_cents: int = 0,
) -> TaxBreakdown:
    """Compute WHT (if buyer is juristic person) and VAT (if registered)."""
    gross = Decimal(gross_cents)
    wht = (gross * wht_rate).quantize(Decimal("1")) if buyer_is_company else Decimal("0")
    net = gross - wht

    vat_applicable = ytd_revenue_cents >= int(VAT_THRESHOLD_BAHT * 100)
    vat = (gross * VAT_RATE).quantize(Decimal("1")) if vat_applicable else Decimal("0")

    if not buyer_is_company:
        note = "Individual buyer — no WHT withheld (recipient self-files)"
    elif vat_applicable:
        note = f"WHT {wht_rate*100}% + VAT 7% (YTD ≥ 1.8M)"
    else:
        note = f"WHT {wht_rate*100}% only (YTD < 1.8M, not VAT-registered)"

    return TaxBreakdown(
        gross_cents=gross_cents,
        currency=currency,
        wht_rate=wht_rate,
        wht_cents=int(wht),
        net_after_wht_cents=int(net),
        vat_applicable=vat_applicable,
        vat_cents=int(vat),
        note=note,
    )


def estimate_ytd_revenue_cents(orders, current_year: int) -> int:
    """Sum amount_cents of paid/fulfilled orders in current year for a given tenant.

    Phase 5+ fix (per deep review): previously included
    `refunded` status in the YTD sum, which inflated the count
    for Thai tax purposes. Refunds reduce gross revenue (per
    rd.go.th + PwC Tax Booklet 2024-25). Now excluded.

    Statuses:
      - paid        -> counted (realized revenue)
      - fulfilled   -> counted (realized revenue)
      - processing  -> NOT counted (not yet realized; not
                       included in this list at all)
      - refunded    -> NOT counted (reverses a counted order)
      - cancelled   -> NOT counted
    """
    from datetime import datetime
    return sum(
        o.amount_cents for o in orders
        if o.status in ("paid", "fulfilled")
        and o.created_at and o.created_at.year == current_year
    )


def days_to_vat_threshold(
    ytd_revenue_cents: int,
    avg_daily_revenue_cents: int,
    threshold_cents: int = int(VAT_THRESHOLD_BAHT * 100),
) -> Optional[int]:
    """Estimate days until cumulative revenue hits 1.8M. None if already over or avg=0."""
    if ytd_revenue_cents >= threshold_cents or avg_daily_revenue_cents <= 0:
        return None
    remaining = threshold_cents - ytd_revenue_cents
    return remaining // avg_daily_revenue_cents
