"""Telegram bot webhook + approval notification tests."""
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import ApprovalStatus, ProductStatus
from graxia.packages.revenue_os.models import Approval, Product
from graxia.packages.revenue_os.services.telegram_service import (
    TelegramClient,
    _telegram_user_map,
    _reverse_user_map,
    get_telegram_chat_id_for_email,
    handle_telegram_update,
    notify_approval_via_telegram,
    verify_telegram_update,
)


# ── HMAC verification ───────────────────────────────────────────────────────

def test_verify_webhook_valid(monkeypatch):
    monkeypatch.setenv("TELEGRAM_SECRET_TOKEN", "my_secret_123")
    assert verify_telegram_update(b"body", "my_secret_123") is True


def test_verify_webhook_invalid(monkeypatch):
    monkeypatch.setenv("TELEGRAM_SECRET_TOKEN", "correct")
    assert verify_telegram_update(b"body", "wrong") is False


def test_verify_webhook_no_secret(monkeypatch):
    monkeypatch.delenv("TELEGRAM_SECRET_TOKEN", raising=False)
    assert verify_telegram_update(b"body", "any") is False


def test_verify_webhook_no_token():
    assert verify_telegram_update(b"body", "") is False


# ── user map ────────────────────────────────────────────────────────────────

def test_telegram_user_map(monkeypatch):
    monkeypatch.setenv("TELEGRAM_USER_MAP", json.dumps({
        "12345": "ceo@example.com",
        "67890": "ops@example.com",
    }))
    m = _telegram_user_map()
    assert m["12345"] == "ceo@example.com"


def test_reverse_user_map(monkeypatch):
    monkeypatch.setenv("TELEGRAM_USER_MAP", json.dumps({"111": "x@y.com"}))
    assert _reverse_user_map()["x@y.com"] == "111"


def test_get_chat_id_for_email(monkeypatch):
    monkeypatch.setenv("TELEGRAM_USER_MAP", json.dumps({"111": "test@example.com"}))
    assert get_telegram_chat_id_for_email("test@example.com") == "111"
    assert get_telegram_chat_id_for_email("nobody@example.com") is None


def test_telegram_user_map_invalid_json(monkeypatch):
    monkeypatch.setenv("TELEGRAM_USER_MAP", "not-json")
    assert _telegram_user_map() == {}


# ── notify approval ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_notify_approval_sends_card(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake-token")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_BASE_URL", "https://bot.example.com")
    monkeypatch.setenv("TELEGRAM_USER_MAP", json.dumps({"12345": "ceo@example.com"}))

    product = Product(name="P", slug="tg-p1", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Post: Big Sale", preview="50% off",
        status=ApprovalStatus.PENDING, requested_by_agent="ContentAgent",
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    mock_client.send_approval_card = AsyncMock(return_value={})

    result = await notify_approval_via_telegram(db_session, approval, client=mock_client)
    assert result["sent"] is True
    mock_client.send_approval_card.assert_called_once()


@pytest.mark.asyncio
async def test_notify_no_base_url(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_WEBHOOK_BASE_URL", "")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("TELEGRAM_USER_MAP", json.dumps({"111": "x@y.com"}))

    product = Product(name="P", slug="tg-p2", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="T", preview="P", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    result = await notify_approval_via_telegram(db_session, approval)
    assert result["sent"] is False
    assert result["reason"] == "no_webhook_base_url"


@pytest.mark.asyncio
async def test_notify_no_user_mapping(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_WEBHOOK_BASE_URL", "https://bot.example.com")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    monkeypatch.setenv("TELEGRAM_USER_MAP", "{}")

    product = Product(name="P", slug="tg-p3", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="T", preview="P", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    result = await notify_approval_via_telegram(db_session, approval)
    assert result["sent"] is False
    assert "no_telegram_user_mapping" in result["reason"]


# ── inbound handling ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_callback_query_approve(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")

    product = Product(name="P", slug="tg-p4", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Approve Me", preview="", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    mock_client.answer_callback = AsyncMock(return_value={})

    body = {"callback_query": {
        "id": "cb-123",
        "data": f"approve:{approval.id}",
        "from": {"id": 12345},
    }}
    result = await handle_telegram_update(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "approved"

    await db_session.refresh(approval)
    assert approval.status == ApprovalStatus.APPROVED
    mock_client.answer_callback.assert_called_once()


@pytest.mark.asyncio
async def test_callback_query_reject(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")

    product = Product(name="P", slug="tg-p5", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Reject Me", preview="", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    mock_client.answer_callback = AsyncMock(return_value={})

    body = {"callback_query": {
        "id": "cb-456",
        "data": f"reject:{approval.id}",
    }}
    result = await handle_telegram_update(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "rejected"

    await db_session.refresh(approval)
    assert approval.status == ApprovalStatus.REJECTED


@pytest.mark.asyncio
async def test_text_approve_command(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")

    product = Product(name="P", slug="tg-p6", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Text Approve", preview="", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    mock_client.send_message = AsyncMock(return_value={})

    body = {"message": {
        "chat": {"id": "12345"},
        "text": f"/approve {approval.id}",
    }}
    result = await handle_telegram_update(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "approved"


@pytest.mark.asyncio
async def test_text_reject_command(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")

    product = Product(name="P", slug="tg-p7", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Text Reject", preview="", status=ApprovalStatus.PENDING,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    mock_client.send_message = AsyncMock(return_value={})

    body = {"message": {
        "chat": {"id": "12345"},
        "text": f"/reject {approval.id}",
    }}
    result = await handle_telegram_update(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "rejected"


@pytest.mark.asyncio
async def test_help_command(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    mock_client = AsyncMock(spec=TelegramClient)
    mock_client.send_message = AsyncMock(return_value={})

    body = {"message": {"chat": {"id": "999"}, "text": "/help"}}
    result = await handle_telegram_update(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "help"
    mock_client.send_message.assert_called_once()


@pytest.mark.asyncio
async def test_unknown_approval_id(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")
    mock_client = AsyncMock(spec=TelegramClient)
    mock_client.answer_callback = AsyncMock(return_value={})

    body = {"callback_query": {
        "id": "cb-nf",
        "data": "approve:00000000-0000-0000-0000-000000000000",
    }}
    result = await handle_telegram_update(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "not_found"


@pytest.mark.asyncio
async def test_already_decided(db_session: AsyncSession, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "fake")

    product = Product(name="P", slug="tg-p8", price_cents=1000, status=ProductStatus.PUBLISHED)
    db_session.add(product)
    await db_session.flush()

    approval = Approval(
        object_type="content_post", object_id=product.id,
        title="Already", preview="", status=ApprovalStatus.APPROVED,
    )
    db_session.add(approval)
    await db_session.commit()

    mock_client = AsyncMock(spec=TelegramClient)
    mock_client.answer_callback = AsyncMock(return_value={})

    body = {"callback_query": {
        "id": "cb-dd",
        "data": f"approve:{approval.id}",
    }}
    result = await handle_telegram_update(db_session, body, client=mock_client)
    assert result["results"][0]["action"] == "already_decided"


@pytest.mark.asyncio
async def test_empty_update():
    result = await handle_telegram_update(MagicMock(), {})
    assert result["processed"] == 0
