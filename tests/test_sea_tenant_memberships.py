"""
tests/test_sea_tenant_memberships.py — Phase 7+ TenantMembership model.

Covers: model insert/read, get_tenant_owner_email returns the
right user, falls back to None on miss, payout_recon integration.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from uuid import uuid4

import pytest


# ── Model tests ────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_tenant_membership_model_insert_and_read(db_session):
    from revenue_os.models import TenantMembership
    mid = str(uuid4())
    row = TenantMembership(
        id=mid,
        tenant_id="t-1",
        user_id="u-1",
        role="tenant_owner",
        created_at=datetime.now(tz=UTC),
        updated_at=datetime.now(tz=UTC),
    )
    db_session.add(row)
    await db_session.commit()

    from sqlalchemy import select
    fetched = (await db_session.execute(
        select(TenantMembership).where(TenantMembership.id == mid)
    )).scalar_one()
    assert fetched.tenant_id == "t-1"
    assert fetched.role == "tenant_owner"


@pytest.mark.asyncio
async def test_tenant_membership_unique_constraint(db_session):
    """Two rows with same (tenant_id, user_id) MUST violate the constraint."""
    from revenue_os.models import TenantMembership
    from sqlalchemy.exc import IntegrityError
    now = datetime.now(tz=UTC)
    db_session.add(TenantMembership(
        id=str(uuid4()), tenant_id="t-2", user_id="u-2",
        role="tenant_owner", created_at=now, updated_at=now,
    ))
    await db_session.commit()

    db_session.add(TenantMembership(
        id=str(uuid4()), tenant_id="t-2", user_id="u-2",
        role="analyst", created_at=now, updated_at=now,
    ))
    with pytest.raises(IntegrityError):
        await db_session.commit()
    await db_session.rollback()


# ── auth_service.get_tenant_owner_email tests ─────────────────────

def test_get_tenant_owner_email_returns_owner():
    """When a tenant_owner membership exists, return the user's email."""
    from revenue_os.services import auth_service
    # Seed the in-memory stores.
    auth_service._users_db["alice@example.com"] = {
        "id": "u-alice", "email": "alice@example.com",
        "hashed_password": "x", "role": "user", "tenant_id": "t-1",
    }
    auth_service.reset_memberships_db()
    auth_service.create_membership(tenant_id="t-1", user_id="u-alice", role="tenant_owner")
    assert auth_service.get_tenant_owner_email("t-1") == "alice@example.com"


def test_get_tenant_owner_email_returns_none_on_miss():
    from revenue_os.services import auth_service
    auth_service.reset_memberships_db()
    assert auth_service.get_tenant_owner_email("t-nonexistent") is None


# ── payout_recon integration ──────────────────────────────────────

@pytest.mark.asyncio
async def test_payout_recon_uses_real_owner_email_when_membership_exists(
    db_session, monkeypatch,
):
    """When get_tenant_owner_email returns a real address, the email
    is sent there (not the placeholder owner@<tenant_id>)."""
    from revenue_os.services import auth_service, payout_recon

    auth_service._users_db["realowner@example.com"] = {
        "id": "u-real-owner", "email": "realowner@example.com",
        "hashed_password": "x", "role": "user", "tenant_id": "t-vat-test",
    }
    auth_service.reset_memberships_db()
    auth_service.create_membership(
        tenant_id="t-vat-test", user_id="u-real-owner", role="tenant_owner",
    )

    # Mock the email queue to capture what was sent.
    captured: list = []

    async def _fake_queue(db, *, to_email, subject, body, email_key):
        captured.append({
            "to_email": to_email, "subject": subject,
            "body": body, "email_key": email_key,
        })

    monkeypatch.setattr(
        "revenue_os.services.payout_recon.EmailService.queue_email",
        _fake_queue,
    )

    await payout_recon._notify_vat_warning(
        db_session, tenant_id="t-vat-test", ytd_cents=180_000_000, days_left=30,
    )

    assert len(captured) == 1
    assert captured[0]["to_email"] == "realowner@example.com"
    assert "VAT Guard" in captured[0]["subject"]


@pytest.mark.asyncio
async def test_payout_recon_falls_back_to_placeholder_when_no_membership(
    db_session, monkeypatch,
):
    """When no tenant_owner membership exists, fall back to
    owner@<tenant_id>."""
    from revenue_os.services import auth_service, payout_recon
    auth_service.reset_memberships_db()

    captured: list = []

    async def _fake_queue(db, *, to_email, subject, body, email_key):
        captured.append({"to_email": to_email, "subject": subject})

    monkeypatch.setattr(
        "revenue_os.services.payout_recon.EmailService.queue_email",
        _fake_queue,
    )

    await payout_recon._notify_vat_warning(
        db_session, tenant_id="t-no-membership", ytd_cents=180_000_000, days_left=30,
    )

    assert len(captured) == 1
    assert captured[0]["to_email"] == "owner@t-no-membership"
