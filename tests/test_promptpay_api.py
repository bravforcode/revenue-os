"""PromptPay API endpoint tests."""
import pytest


def test_promptpay_api_importable():
    """Verify api.promptpay module can be imported."""
    from graxia.packages.revenue_os.api.promptpay import router, PromptPayQRRequest, PromptPayQRResponse
    assert router is not None


def test_promptpay_api_request_validation():
    from graxia.packages.revenue_os.api.promptpay import PromptPayQRRequest
    req = PromptPayQRRequest(identifier="0812345678")
    assert req.identifier == "0812345678"
    assert req.amount_thb is None
    assert req.kind == "auto"
    assert req.dynamic is False


def test_promptpay_api_request_with_amount():
    from graxia.packages.revenue_os.api.promptpay import PromptPayQRRequest
    req = PromptPayQRRequest(identifier="0812345678", amount_thb=199.50, dynamic=True)
    assert req.amount_thb == 199.50
    assert req.dynamic is True


def test_promptpay_api_response_model():
    from graxia.packages.revenue_os.api.promptpay import PromptPayQRResponse
    resp = PromptPayQRResponse(
        payload="00020101021129370016A0000006770101110115006681234567853027645802TH6304ABCD",
        identifier_type="mobile",
    )
    assert resp.valid is True
    assert resp.currency == "THB"
    assert resp.format == "EMVCo"


def test_promptpay_validate_request():
    from graxia.packages.revenue_os.api.promptpay import PromptPayValidateRequest
    req = PromptPayValidateRequest(payload="00020101021129370016A0000006770101110115006681234567853027645802TH6304ABCD")
    assert len(req.payload) > 0
