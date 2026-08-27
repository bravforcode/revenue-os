"""Dead-letter queue tests — retry logic and manual review."""
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from graxia.packages.revenue_os.enums import (
    LedgerEntryType, OrderStatus, ProductStatus,
)
from graxia.packages.revenue_os.models import LedgerEntry, Order, Product, WebhookEvent
from graxia.packages.revenue_os.services.promptpay_dead_letter import (
    get_dead_letters,
    mark_unmatched,
    retry_dead_letters,
    MAX_RETRIES,
)


async def _create_order(db: AsyncSession, platform_order_id: str,
                         status: OrderStatus = OrderStatus.PENDING,
                         amount_cents: int = 5000) -> Order:
    product = Product(name="DL Test", slug="dl-test", price_cents=amount_cents,
                      status=ProductStatus.PUBLISHED)
    db.add(product)
    await db.commit()
    from graxia.packages.revenue_os.services.order_service import OrderService
    order = await OrderService.create_order(
        db, platform="promptpay", platform_order_id=platform_order_id,
        customer_email="dl@example.com", product_id=product.id,
        amount_cents=amount_cents,
    )
    order.status = status
    await db.commit()
    return order


async def _create_dead_letter(db: AsyncSession, callback_id: str,
                               body: dict, retry_count: int = 1) -> WebhookEvent:
    event = WebhookEvent(
        provider="promptpay", event_id=callback_id,
        event_type="payment_confirmed", payload=body,
        processed=False, processing_error="no_matching_order",
        retry_count=retry_count,
        platform="promptpay", platform_event_id=callback_id,
    )
    db.add(event)
    await db.commit()
    return event


@pytest.mark.asyncio
async def test_mark_unmatched_creates_dead_letter(db_session: AsyncSession):
    """mark_unmatched sets retry_count and processing_error on WebhookEvent."""
    event = WebhookEvent(
        provider="promptpay", event_id="cb-new",
        event_type="payment_confirmed", payload={},
        processed=False, platform="promptpay", platform_event_id="cb-new",
    )
    db_session.add(event)
    await db_session.commit()

    await mark_unmatched(db_session, "cb-new", {}, error="no_matching_order")

    from sqlalchemy import select
    refreshed = await db_session.scalar(
        select(WebhookEvent).where(WebhookEvent.event_id == "cb-new")
    )
    assert refreshed.retry_count == 1
    assert refreshed.processing_error == "no_matching_order"


@pytest.mark.asyncio
async def test_retry_resolves_when_order_appears(db_session: AsyncSession):
    """Dead letter is resolved when matching order is created later."""
    order = await _create_order(db_session, "DL-RESOLVE-1", OrderStatus.PENDING)
    body = {
        "callback_id": "cb-resolve-1",
        "transaction_id": "txn-resolve-1",
        "order_id": "DL-RESOLVE-1",
        "amount_thb": 50.0,
        "status": "success",
    }
    await _create_dead_letter(db_session, "cb-resolve-1", body, retry_count=1)

    result = await retry_dead_letters(db_session)
    assert result["skipped"] is False
    assert result["matched"] == 1

    # Verify order is now PAID
    await db_session.refresh(order)
    assert order.status == OrderStatus.PAID


@pytest.mark.asyncio
async def test_retry_increments_retry_count(db_session: AsyncSession):
    """When no match found, retry_count increments toward MAX_RETRIES."""
    body = {"callback_id": "cb-retry-inc", "status": "success", "amount_thb": 999.99}
    await _create_dead_letter(db_session, "cb-retry-inc", body, retry_count=1)

    result = await retry_dead_letters(db_session)
    assert result["matched"] == 0
    assert result["failed"] == 1

    from sqlalchemy import select
    event = await db_session.scalar(
        select(WebhookEvent).where(WebhookEvent.event_id == "cb-retry-inc")
    )
    assert event.retry_count == 2


@pytest.mark.asyncio
async def test_retry_stops_at_max_retries(db_session: AsyncSession):
    """Callbacks at MAX_RETRIES are not retried."""
    body = {"callback_id": "cb-maxed", "status": "success", "amount_thb": 100}
    await _create_dead_letter(db_session, "cb-maxed", body, retry_count=MAX_RETRIES)

    result = await retry_dead_letters(db_session)
    assert result["retried"] == 0  # skipped because retry_count >= MAX_RETRIES


@pytest.mark.asyncio
async def test_retry_amount_fallback(db_session: AsyncSession):
    """Dead letter retries amount-based matching when order_id is absent."""
    order = await _create_order(db_session, "DL-AMT-1", OrderStatus.PENDING, amount_cents=7777)
    body = {"callback_id": "cb-amt-retry", "status": "success", "amount_thb": 77.77}
    await _create_dead_letter(db_session, "cb-amt-retry", body, retry_count=1)

    result = await retry_dead_letters(db_session)
    assert result["matched"] == 1
    await db_session.refresh(order)
    assert order.status == OrderStatus.PAID


@pytest.mark.asyncio
async def test_get_dead_letters_returns_list(db_session: AsyncSession):
    """get_dead_letters returns all dead-lettered callbacks."""
    body = {"callback_id": "cb-list-1", "status": "success", "amount_thb": 50}
    await _create_dead_letter(db_session, "cb-list-1", body)
    body2 = {"callback_id": "cb-list-2", "status": "success", "amount_thb": 60}
    await _create_dead_letter(db_session, "cb-list-2", body2, retry_count=MAX_RETRIES)

    # Default: only non-exhausted
    items = await get_dead_letters(db_session, include_exhausted=False)
    assert len(items) == 1
    assert items[0]["callback_id"] == "cb-list-1"

    # With exhausted
    items = await get_dead_letters(db_session, include_exhausted=True)
    assert len(items) == 2


@pytest.mark.asyncio
async def test_get_dead_letters_empty(db_session: AsyncSession):
    items = await get_dead_letters(db_session)
    assert items == []
