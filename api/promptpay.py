"""PromptPay QR generation API endpoints.

POST /api/promptpay/qr      — generate PromptPay QR payload from identifier
POST /api/promptpay/qr/png  — generate PromptPay QR as PNG image
POST /api/promptpay/validate — validate a PromptPay EMVCo payload
"""
from __future__ import annotations

import io
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

import qrcode
from qrcode.image.styledpil import StyledPilImage
from qrcode.image.styles.moduledrawers import RoundedModuleDrawer

from ..core.promptpay import (
    build_promptpay_payload,
    promptpay_qr_image_data,
    validate_promptpay_payload,
)

router = APIRouter()


class PromptPayQRRequest(BaseModel):
    identifier: str = Field(
        ..., min_length=1, max_length=30,
        description="Thai mobile (08x-xxx-xxxx), tax ID (13 digits), or e-wallet (15 digits)",
    )
    amount_thb: Optional[float] = Field(
        None, gt=0,
        description="Amount in THB. Omit for static QR (no fixed amount).",
    )
    kind: str = Field(
        "auto",
        pattern="^(auto|mobile|tax_id|ewallet)$",
        description="ID type hint. 'auto' detects from format.",
    )
    dynamic: bool = Field(
        False,
        description="True for dynamic QR (amount required for payment), False for static.",
    )


class PromptPayQRResponse(BaseModel):
    payload: str
    format: str = "EMVCo"
    currency: str = "THB"
    amount_thb: Optional[float] = None
    identifier_type: str
    valid: bool = True


class PromptPayValidateRequest(BaseModel):
    payload: str = Field(..., min_length=20, max_length=200)


class PromptPayValidateResponse(BaseModel):
    valid: bool
    payload: str


@router.post("/promptpay/qr", response_model=PromptPayQRResponse)
async def generate_promptpay_qr(req: PromptPayQRRequest):
    """Generate a PromptPay EMVCo QR payload.

    The payload can be rendered as a QR code using any QR library.
    For dynamic QR (payment amount fixed), set dynamic=True and provide amount_thb.
    """
    try:
        payload = build_promptpay_payload(
            identifier=req.identifier,
            amount_thb=req.amount_thb,
            kind=req.kind,
            dynamic=req.dynamic,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    data = promptpay_qr_image_data(payload)
    return PromptPayQRResponse(**data, valid=True)


@router.post("/promptpay/qr/png")
async def generate_promptpay_qr_png(
    req: PromptPayQRRequest,
    size: int = Query(300, ge=100, le=2000, description="Image size in pixels"),
    border: int = Query(2, ge=1, le=10, description="QR code border modules"),
):
    """Generate a PromptPay QR code as a PNG image.

    Returns a PNG image directly (Content-Type: image/png).
    The payload is the same as /promptpay/qr but rendered as an image.
    """
    try:
        payload = build_promptpay_payload(
            identifier=req.identifier,
            amount_thb=req.amount_thb,
            kind=req.kind,
            dynamic=req.dynamic,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    qr = qrcode.QRCode(
        version=None,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=max(1, size // 40),
        border=border,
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

    return StreamingResponse(
        buf,
        media_type="image/png",
        headers={
            "Content-Disposition": f'attachment; filename="promptpay-qr.png"',
        },
    )


@router.post("/promptpay/validate", response_model=PromptPayValidateResponse)
async def validate_promptpay_qr(req: PromptPayValidateRequest):
    """Validate a PromptPay EMVCo QR payload by checking CRC."""
    valid = validate_promptpay_payload(req.payload)
    return PromptPayValidateResponse(valid=valid, payload=req.payload)
