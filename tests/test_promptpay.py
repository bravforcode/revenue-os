"""PromptPay QR generation tests — EMVCo payload, CRC16, identifier validation."""
import re
import pytest

from graxia.packages.revenue_os.core.promptpay import (
    _crc16_ccitt,
    _validate_and_normalize_id,
    build_promptpay_payload,
    promptpay_mobile,
    promptpay_tax_id,
    promptpay_qr_image_data,
    validate_promptpay_payload,
)


# ── CRC16 ───────────────────────────────────────────────────────────────────

def test_crc16_known_vector():
    """CRC16-CCITT-FALSE of '123456789' = 0x29B1."""
    assert _crc16_ccitt(b"123456789") == "29B1"


def test_crc16_empty():
    assert _crc16_ccitt(b"") == "FFFF"


def test_crc16_promptpay_known():
    """Known-good PromptPay payload (static QR, mobile, no amount) must have valid CRC."""
    payload = build_promptpay_payload("0812345678", kind="mobile")
    assert validate_promptpay_payload(payload)


# ── Identifier normalization ────────────────────────────────────────────────

def test_mobile_leading_zero():
    normalized, tag = _validate_and_normalize_id("0812345678", "mobile")
    assert normalized == "000066812345678"  # zfill(15)
    assert tag == "01"


def test_mobile_66_prefix():
    normalized, tag = _validate_and_normalize_id("66812345678", "mobile")
    assert normalized == "000066812345678"  # zfill(15)
    assert tag == "01"


def test_tax_id_13_digits():
    normalized, tag = _validate_and_normalize_id("1234567890123", "tax_id")
    assert normalized == "001234567890123"  # zfill(15)
    assert tag == "02"


def test_ewallet_15_digits():
    normalized, tag = _validate_and_normalize_id("123456789012345", "ewallet")
    assert normalized == "123456789012345"
    assert tag == "03"


def test_auto_detect_mobile():
    normalized, tag = _validate_and_normalize_id("0812345678", "auto")
    assert tag == "01"
    assert normalized == "000066812345678"  # zfill(15)


def test_auto_detect_tax_id():
    normalized, tag = _validate_and_normalize_id("1234567890123", "auto")
    assert tag == "02"


def test_invalid_id_raises():
    with pytest.raises(ValueError, match="Cannot determine"):
        _validate_and_normalize_id("abc", "auto")


def test_invalid_mobile_raises():
    with pytest.raises(ValueError):
        _validate_and_normalize_id("12345", "mobile")


# ── Payload structure ───────────────────────────────────────────────────────

def test_static_payload_no_amount():
    payload = build_promptpay_payload("0812345678", kind="mobile")
    assert payload.startswith("000201")  # tag 00 = "01"
    assert payload[4:6] == "01"         # value of tag 00 is "01" (length=2)
    assert "764" in payload             # currency THB
    assert "TH" in payload             # country code
    assert "6304" in payload            # CRC tag
    assert len(payload) > 30


def test_static_payload_with_amount():
    payload = build_promptpay_payload("0812345678", amount_thb=199.50, kind="mobile")
    assert "54" in payload              # amount tag
    assert "199.50" in payload          # amount value


def test_dynamic_payload():
    payload = build_promptpay_payload("0812345678", amount_thb=50.0, kind="mobile", dynamic=True)
    assert validate_promptpay_payload(payload)


def test_payload_15_digit_padded():
    """Mobile IDs are padded to 15 digits in the sub-ID."""
    payload = build_promptpay_payload("0812345678", kind="mobile")
    # sub-ID for mobile (tag 01) = 15 digits starting with 0066
    assert "0066812345678" in payload


def test_amount_must_be_positive():
    with pytest.raises(ValueError, match="positive"):
        build_promptpay_payload("0812345678", amount_thb=0, kind="mobile")


def test_amount_negative_raises():
    with pytest.raises(ValueError):
        build_promptpay_payload("0812345678", amount_thb=-100, kind="mobile")


# ── Convenience builders ────────────────────────────────────────────────────

def test_promptpay_mobile_shortcut():
    payload = promptpay_mobile("0812345678")
    assert validate_promptpay_payload(payload)
    assert payload.startswith("000201")


def test_promptpay_tax_id_shortcut():
    payload = promptpay_tax_id("1234567890123")
    assert validate_promptpay_payload(payload)


def test_promptpay_mobile_with_amount():
    payload = promptpay_mobile("0812345678", amount_thb=250.00, dynamic=True)
    assert validate_promptpay_payload(payload)
    assert "250.00" in payload


# ── QR image data ───────────────────────────────────────────────────────────

def test_qr_image_data_static():
    payload = promptpay_mobile("0812345678")
    data = promptpay_qr_image_data(payload)
    assert data["format"] == "EMVCo"
    assert data["currency"] == "THB"
    assert data["amount_thb"] is None


def test_qr_image_data_with_amount():
    payload = promptpay_mobile("0812345678", amount_thb=99.50)
    data = promptpay_qr_image_data(payload)
    assert data["amount_thb"] == 99.50


# ── Validation ──────────────────────────────────────────────────────────────

def test_validate_promptpay_payload_valid():
    payload = promptpay_mobile("0812345678")
    assert validate_promptpay_payload(payload) is True


def test_validate_promptpay_payload_invalid_crc():
    """Tampered CRC must fail validation."""
    payload = promptpay_mobile("0812345678")
    tampered = payload[:-4] + "0000"
    assert validate_promptpay_payload(tampered) is False


def test_validate_promptpay_payload_too_short():
    assert validate_promptpay_payload("0002") is False


def test_validate_promptpay_payload_wrong_prefix():
    assert validate_promptpay_payload("99990201011100A0000006770101110115006681234567853027645802TH63040000") is False
