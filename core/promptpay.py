"""PromptPay QR Code generation — EMVCo QR Code Standard for Thailand.

Implements the PromptPay payload format (merchant-presented static QR)
per Bank of Thailand BOT MBA 3/2560.

The payload uses EMVCo TLV (Tag-Length-Value) encoding:
  - Tag 00: Payload Format Indicator (01)
  - Tag 01: Point of Initiation Method (11 = static, 12 = dynamic)
  - Tag 29/30: Merchant Account Info (PromptPay under G000A0006000000)
  - Tag 53: Transaction Currency (764 = THB)
  - Tag 54: Transaction Amount
  - Tag 58: Country Code (TH)
  - Tag 63: CRC16 (CCITT-FALSE)

Reference: BOT MBA 3/2560 (PromptPay QR Standard)
"""
from __future__ import annotations

import hashlib
import re
from typing import Optional

import structlog

logger = structlog.get_logger()

# ── EMVCo constants ─────────────────────────────────────────────────────────

_PAYLOAD_FORMAT = "01"
_INITIATION_STATIC = "11"
_INITIATION_DYNAMIC = "12"
_PROMPTPAY_GNI = "A000000677010111"  # PromptPay global network identifier
_CURRENCY_THB = "764"
_COUNTRY_CODE = "TH"
_CRC_TAG = "63"

# Thai national ID format: 13 digits (no dashes)
_THAI_ID_RE = re.compile(r"^\d{13}$")
# Thai mobile: 0 followed by 9 digits (10 digits, or 66 prefix 12 digits)
_THAI_MOBILE_RE = re.compile(r"^(?:0\d{9}|66\d{9,10})$")
# E-Wallet: 15 digits
_EWALLET_RE = re.compile(r"^\d{15}$")


# ── CRC16-CCITT (IBM/ANSI) ─────────────────────────────────────────────────

def _crc16_ccitt(data: bytes) -> str:
    """Compute CRC16-CCITT-FALSE (polynomial 0x1021, init 0xFFFF).

    This is the CRC specified in the EMVCo QR Code Specification.
    """
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ 0x1021
            else:
                crc <<= 1
            crc &= 0xFFFF
    return f"{crc:04X}"


# ── TLV encoding ───────────────────────────────────────────────────────────

def _tlv(tag: str, value: str) -> str:
    """Encode a single Tag-Length-Value field."""
    return f"{tag}{len(value):02d}{value}"


def _validate_and_normalize_id(identifier: str, kind: str = "auto") -> tuple[str, str]:
    """Validate and normalize Thai PromptPay identifier.

    Returns (normalized_id, sub_id_tag).
    Raises ValueError for invalid input.
    """
    clean = re.sub(r"[-\s]", "", identifier)

    if kind == "mobile" or (kind == "auto" and _THAI_MOBILE_RE.match(clean)):
        # Mobile: strip leading 0, prepend 0066, pad to 15 digits
        if clean.startswith("0"):
            normalized = "0066" + clean[1:]
        elif clean.startswith("66"):
            normalized = "00" + clean
        else:
            raise ValueError(f"Invalid Thai mobile number: {identifier}")
        return normalized.zfill(15), "01"  # sub-ID tag 01 = mobile

    if kind == "tax_id" or (kind == "auto" and _THAI_ID_RE.match(clean)):
        # National ID / Tax ID: 13 digits, used as-is with padding
        return clean.zfill(15), "02"  # sub-ID tag 02 = tax ID / national ID

    if kind == "ewallet" or (kind == "auto" and _EWALLET_RE.match(clean)):
        # E-Wallet: 15 digits
        return clean.zfill(15), "03"  # sub-ID tag 03 = e-wallet

    raise ValueError(
        f"Cannot determine PromptPay ID type for {identifier!r}. "
        "Expected: 10-digit mobile (0xx-xxx-xxxx), 13-digit Thai ID, or 15-digit e-wallet."
    )


# ── QR payload builder ─────────────────────────────────────────────────────

def build_promptpay_payload(
    identifier: str,
    amount_thb: Optional[float] = None,
    *,
    kind: str = "auto",
    dynamic: bool = False,
) -> str:
    """Build PromptPay EMVCo QR payload string (before CRC).

    Args:
        identifier: Thai mobile number, national ID/tax ID, or e-wallet number.
        amount_thb: Optional amount in THB. If None, static QR (no fixed amount).
        kind: ID type hint ("auto", "mobile", "tax_id", "ewallet").
        dynamic: If True, use dynamic QR (12); otherwise static (11).

    Returns:
        Complete EMVCo payload string including CRC (e.g. "0002010102...6304XXXX").
    """
    normalized_id, sub_tag = _validate_and_normalize_id(identifier, kind)

    # Build Merchant Account Info (tag 29)
    merchant_account = _tlv("00", _PROMPTPAY_GNI) + _tlv(sub_tag, normalized_id)
    merchant_info_block = _tlv("29", merchant_account)

    # Core payload
    payload = (
        _tlv("00", _PAYLOAD_FORMAT)
        + _tlv("01", _INITIATION_DYNAMIC if dynamic else _INITIATION_STATIC)
        + merchant_info_block
        + _tlv("53", _CURRENCY_THB)
        + _tlv("58", _COUNTRY_CODE)
    )

    # Add amount if provided (dynamic QR)
    if amount_thb is not None:
        if amount_thb <= 0:
            raise ValueError(f"Amount must be positive, got {amount_thb}")
        amount_str = f"{amount_thb:.2f}"
        # Insert amount after currency, before country
        payload = (
            _tlv("00", _PAYLOAD_FORMAT)
            + _tlv("01", _INITIATION_DYNAMIC if dynamic else _INITIATION_STATIC)
            + merchant_info_block
            + _tlv("53", _CURRENCY_THB)
            + _tlv("54", amount_str)
            + _tlv("58", _COUNTRY_CODE)
        )

    # Append CRC placeholder, compute CRC, replace
    payload_with_crc_placeholder = payload + _CRC_TAG + "04"
    crc = _crc16_ccitt(payload_with_crc_placeholder.encode("ascii"))
    return payload_with_crc_placeholder + crc


# ── Convenience builders ────────────────────────────────────────────────────

def promptpay_mobile(mobile: str, amount_thb: Optional[float] = None,
                      dynamic: bool = False) -> str:
    """Generate PromptPay QR payload for a Thai mobile number."""
    return build_promptpay_payload(mobile, amount_thb, kind="mobile", dynamic=dynamic)


def promptpay_tax_id(tax_id: str, amount_thb: Optional[float] = None,
                      dynamic: bool = False) -> str:
    """Generate PromptPay QR payload for a Thai tax ID / national ID."""
    return build_promptpay_payload(tax_id, amount_thb, kind="tax_id", dynamic=dynamic)


def promptpay_qr_image_data(payload: str) -> dict:
    """Return a dict suitable for QR image generation.

    The payload is the raw EMVCo string; the caller can render it as a QR
    code using any QR library (qrcode, segno, etc.).  This function returns
    metadata useful for display.

    Returns:
        {"payload": str, "format": "EMVCo", "currency": "THB",
         "amount_thb": float|None, "identifier_type": str}
    """
    # Extract amount if present (tag 54)
    amount_thb = None
    if "54" in payload:
        idx = payload.index("54")
        length = int(payload[idx + 2: idx + 4])
        amount_str = payload[idx + 4: idx + 4 + length]
        try:
            amount_thb = float(amount_str)
        except ValueError:
            pass

    # Identify identifier type from merchant account
    id_type = "unknown"
    if "02" in payload[50:80]:  # tax ID sub-tag
        id_type = "tax_id"
    elif "01" in payload[50:80]:  # mobile sub-tag
        id_type = "mobile"
    elif "03" in payload[50:80]:  # e-wallet sub-tag
        id_type = "ewallet"

    return {
        "payload": payload,
        "format": "EMVCo",
        "currency": "THB",
        "amount_thb": amount_thb,
        "identifier_type": id_type,
    }


def validate_promptpay_payload(payload: str) -> bool:
    """Validate a PromptPay EMVCo payload by checking CRC.

    Returns True if the CRC matches, False otherwise.
    """
    if len(payload) < 10:
        return False
    if not payload.startswith("000201"):
        return False
    # CRC is last 4 chars
    provided_crc = payload[-4:]
    body = payload[:-4]
    computed_crc = _crc16_ccitt(body.encode("ascii"))
    return provided_crc == computed_crc
