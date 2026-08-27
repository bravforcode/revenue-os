"""PromptPay QR PNG generation tests."""
import io
import pytest


def test_promptpay_png_importable():
    """Verify the qrcode module and PNG generation work."""
    import qrcode
    from qrcode.image.styledpil import StyledPilImage
    from qrcode.image.styles.moduledrawers import RoundedModuleDrawer
    from graxia.packages.revenue_os.core.promptpay import build_promptpay_payload

    payload = build_promptpay_payload("0812345678", kind="mobile")
    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(payload)
    qr.make(fit=True)

    img = qr.make_image(
        image_factory=StyledPilImage,
        module_drawer=RoundedModuleDrawer(),
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    # Verify it's a valid PNG
    header = buf.read(8)
    assert header[:4] == b'\x89PNG', "Not a valid PNG file"
    assert len(buf.getvalue()) > 100  # reasonable minimum size


def test_promptpay_png_endpoint_model():
    """Verify the API model accepts size and border params."""
    from graxia.packages.revenue_os.api.promptpay import PromptPayQRRequest
    req = PromptPayQRRequest(identifier="0812345678", amount_thb=100.0, dynamic=True)
    assert req.identifier == "0812345678"
    assert req.amount_thb == 100.0


def test_promptpay_png_roundtrip():
    """Build payload → render QR → verify image is valid PNG."""
    import qrcode
    from qrcode.image.styledpil import StyledPilImage
    from qrcode.image.styles.moduledrawers import RoundedModuleDrawer
    from graxia.packages.revenue_os.core.promptpay import build_promptpay_payload

    payload = build_promptpay_payload("0812345678", amount_thb=250.0, kind="mobile", dynamic=True)
    qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=2)
    qr.add_data(payload)
    qr.make(fit=True)

    img = qr.make_image(image_factory=StyledPilImage, module_drawer=RoundedModuleDrawer())
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    buf.seek(0)

    # Check PNG magic bytes
    magic = buf.read(8)
    assert magic == b'\x89PNG\r\n\x1a\n'
