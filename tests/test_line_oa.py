"""LINE OA webhook + approval notification tests."""
import base64
import hashlib
import hmac
import json
import os
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import ApprovalStatus, ProductStatus
from graxia.packages.revenue_os.models import Approval, Product
from graxia.packages.revenue_os.services.line_oa_service import (
    LineClient,
    _line_user_map,
    _reverse_user_map,
    get_line_user_id_for_email,
    handle_line_webhook,
    notify_approval_via_line,
    verify_line_webhook,
)


# ── HMAC verification ───────────────────────────────────────────────────────

def test_verify_line_webhook_valid(monkeypatch):
    body = b'{"events":[]}'
    secret = "test_secret_123"
    monkeypatch.setenv("LINE_CHANNEL_SECRET", secret)
    sig = base64.b64encode(
        hmac.new(secret.encode("utf-8"), body, hashlib.sha256).digest()
    ).decode("utf-8")
    assert verify_line_webhook(body, sig) is True


def test_verify_line_webhook_invalid_sig(monkeypatch):
    body = b'{"events":[]}'
    monkeypatch.setenv("LINE_CHANNEL_SECRET", "test_secret")
    assert verify_line_webhook(body, "WRONGSIG") is False


def test_verify_line_webhook_no_secret(monkeypatch):
    monkeypatch.delenv("LINE_CHANNEL_SECRET", raising=False)
    assert verify_line_webhook(b"body", "sig") is False


def test_verify_line_webhook_no_signature():
    assert verify_line_webhook(b"body", "") is False


# ── user map ────────────────────────────────────────────────────────────────

def test_line_user_map_json(monkeypatch):
    monkeypatch.setenv("LINE_USER_MAP", json.dumps({
        "U123456": "ceo@example.com",
        "U789012": "ops@example.com",
    }))
    user_map = _line_user_map()
    assert user_map["U123456"] == "ceo@example.com"


def test_reverse_user_map(monkeypatch):
    monkeypatch.setenv("LINE_USER_MAP", json.dumps({"U123": "test@example.com"}))
    rev = _reverse_user_map()
    assert rev["test@example.com"] == "U123"


def test_get_line_user_id_for_email(monkeypatch):
    monkeypatch.setenv("LINE_USER_MAP", json.dumps({"U123": "test@example.com"}))
    assert get_line_user_id_for_email("test@example.com") == "U123"
    assert get_line_user_id_for_email("nobody@example.com") is None


def test_line_user_map_invalid_json(monkeypatch):
    monkeypatch.setenv("LINE_USER_MAP", "not-json")
    assert _line_user_map() == {}


# ── notify approval ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_notify_approval_pushes_card(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token")
    monkeypatch.setenv("LINE_WEBHOOK_BASE_URL", "https://bot.example.com")
    monkeypatch.setenv("LINE_USER_MAP", json.dumps({"U-CEO": "ceo@example.com"}))

    product = Product(name="P", slug="p", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post",
        object_id=product.id,
        title="Post: Big Sale",
        preview="Check out our 50% off",
        status=ApprovalStatus.PENDING,
        requested_by_agent="ContentAgent",
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_approval_card = AsyncMock(return_value={})

    result = await notify_approval_via_line(db_session, approval, client=mock_client)
    assert result["sent"] is True
    mock_client.push_approval_card.assert_called_once()


@pytest.mark.asyncio
async def test_notify_approval_no_base_url(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_WEBHOOK_BASE_URL", "")
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")
    monkeypatch.setenv("LINE_USER_MAP", json.dumps({"U1": "x@y.com"}))

    product = Product(name="P", slug="p2", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="T", preview="P", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    result = await notify_approval_via_line(db_session, approval)
    assert result["sent"] is False
    assert result["reason"] == "no_webhook_base_url"


@pytest.mark.asyncio
async def test_notify_approval_no_user_mapping(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_WEBHOOK_BASE_URL", "https://bot.example.com")
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")
    monkeypatch.setenv("LINE_USER_MAP", "{}")

    product = Product(name="P", slug="p3", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="T", preview="P", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    result = await notify_approval_via_line(db_session, approval)
    assert result["sent"] is False
    assert "no_line_user_mapping" in result["reason"]


# ── LINE webhook handling ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_handle_text_approve_command(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")

    product = Product(name="P", slug="p4", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Approve Me", preview="", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    body = {
        "events": [{
            "type": "message",
            "source": {"userId": "U-CEO"},
            "message": {"type": "text", "text": f"/approve {approval.id}"},
        }]
    }
    result = await handle_line_webhook(db_session, body, client=mock_client)
    assert result["processed"] == 1
    assert result["results"][0]["action"] == "approved"

    await db_session.refresh(approval)
    assert approval.status == ApprovalStatus.APPROVED
    assert approval.reviewed_at is not None


@pytest.mark.asyncio
async def test_handle_text_reject_command(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")

    product = Product(name="P", slug="p5", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Reject Me", preview="", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    body = {
        "events": [{
            "type": "message",
            "source": {"userId": "U-CEO"},
            "message": {"type": "text", "text": f"/reject {approval.id}"},
        }]
    }
    result = await handle_line_webhook(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "rejected"
    await db_session.refresh(approval)
    assert approval.status == ApprovalStatus.REJECTED


@pytest.mark.asyncio
async def test_handle_postback_approve(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")

    product = Product(name="P", slug="p6", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Postback Test", preview="", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    body = {
        "events": [{
            "type": "postback",
            "source": {"userId": "U-CEO"},
            "postback": {"data": f"approval_id={approval.id}&decision=approved"},
        }]
    }
    result = await handle_line_webhook(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "approved"
    await db_session.refresh(approval)
    assert approval.status == ApprovalStatus.APPROVED


@pytest.mark.asyncio
async def test_handle_help_command(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")
    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    body = {
        "events": [{
            "type": "message",
            "source": {"userId": "U1"},
            "message": {"type": "text", "text": "/help"},
        }]
    }
    result = await handle_line_webhook(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "help"
    mock_client.push_text.assert_called_once()


@pytest.mark.asyncio
async def test_handle_unknown_approval_id(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")
    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    body = {
        "events": [{
            "type": "message",
            "source": {"userId": "U1"},
            "message": {"type": "text", "text": "/approve 00000000-0000-0000-0000-000000000000"},
        }]
    }
    result = await handle_line_webhook(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "not_found"


@pytest.mark.asyncio
async def test_handle_already_decided(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake")

    product = Product(name="P", slug="p7", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Already Done", preview="", status=ApprovalStatus.APPROVED,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=LineClient)
    mock_client.push_text = AsyncMock(return_value={})

    body = {
        "events": [{
            "type": "message",
            "source": {"userId": "U1"},
            "message": {"type": "text", "text": f"/approve {approval.id}"},
        }]
    }
    result = await handle_line_webhook(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "already_decided"


@pytest.mark.asyncio
async def test_empty_events_returns_zero():
    result = await handle_line_webhook(MagicMock(), {"events": []})
    assert result["processed"] == 0
