"""DB-backed tests for user persistence (migration 008).

The user store is a read-through cache: _users_db dict first, User
table as the source of truth across restarts. These tests use the
live test DB (db_session fixture) and prove:
  1. create_user persists a User row.
  2. A simulated restart (dict wiped) still authenticates via DB fallback.
  3. get_user_by_id works after a dict wipe.
  4. _load_users_from_db hydrates the dict.
  5. update/deactivate write through to the DB row.
"""
from __future__ import annotations

import pytest

from revenue_os.services import auth_service
from revenue_os.services.auth_service import (
    UserCreate,
    _load_users_from_db,
    authenticate_user,
    create_user,
    deactivate_user,
    get_user_by_id,
    update_user_role,
)


@pytest.fixture
def _route_internal_sessions_to_test_db(db_session, monkeypatch):
    """get_user_by_id/get_user_by_email open their OWN session via
    get_db_session(), which reads the DATABASE_URL env (dev DB), NOT
    the test DB. Patch both module identities to yield the test
    session so the DB-fallback paths are exercised deterministically
    regardless of test execution order or db.py URL caching."""
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _factory(*args, **kwargs):
        yield db_session

    for mod_path in ("revenue_os.db", "graxia.packages.revenue_os.db"):
        try:
            mod = __import__(mod_path, fromlist=["get_db_session"])
            monkeypatch.setattr(mod, "get_db_session", _factory)
        except Exception:
            pass
    return db_session


@pytest.mark.asyncio
async def test_create_user_persists_row(db_session):
    from revenue_os.models import User
    from sqlalchemy import select

    email = "persist1@example.com"
    auth_service._users_db.pop(email, None)
    await create_user(db_session, UserCreate(
        email=email, password="secret123", name="P1", role="viewer",
    ))
    await db_session.commit()
    row = await db_session.scalar(select(User).where(User.email == email))
    assert row is not None
    assert row.role == "viewer"
    assert row.is_active is True


@pytest.mark.asyncio
async def test_authenticate_after_simulated_restart(db_session):
    """Wipe the dict (fresh process) -> authenticate must hit the DB."""
    email = "persist2@example.com"
    auth_service._users_db.pop(email, None)
    await create_user(db_session, UserCreate(
        email=email, password="secret123", name="P2", role="manager",
    ))
    await db_session.commit()

    # Simulate a restart: dict empty, row in DB.
    auth_service._users_db.clear()
    auth_service._seed_admin()  # reseed only the dev admin, not our user
    assert email not in auth_service._users_db

    user = await authenticate_user(db_session, email, "secret123")
    assert user is not None
    assert user["email"] == email
    assert user["role"] == "manager"
    assert "hashed_password" not in user
    # Dict hydrated as a side effect.
    assert email in auth_service._users_db

    # Wrong password still fails (and does not raise).
    assert await authenticate_user(db_session, email, "wrong") is None


@pytest.mark.asyncio
async def test_get_user_by_id_after_dict_wipe(db_session, _route_internal_sessions_to_test_db):
    email = "persist3@example.com"
    auth_service._users_db.pop(email, None)
    created = await create_user(db_session, UserCreate(
        email=email, password="secret123", name="P3",
    ))
    await db_session.commit()
    uid = created["id"]

    auth_service._users_db.clear()
    auth_service._seed_admin()

    found = await get_user_by_id(uid)
    assert found is not None
    assert found["email"] == email


@pytest.mark.asyncio
async def test_load_users_from_db_hydrates(db_session):
    email = "persist4@example.com"
    auth_service._users_db.pop(email, None)
    await create_user(db_session, UserCreate(
        email=email, password="secret123", name="P4",
    ))
    await db_session.commit()

    auth_service._users_db.clear()
    n = await _load_users_from_db(db_session)
    assert n >= 1
    assert email in auth_service._users_db


@pytest.mark.asyncio
async def test_update_and_deactivate_write_through(db_session):
    from revenue_os.models import User
    from sqlalchemy import select

    email = "persist5@example.com"
    auth_service._users_db.pop(email, None)
    created = await create_user(db_session, UserCreate(
        email=email, password="secret123", name="P5",
    ))
    await db_session.commit()

    updated = await update_user_role(db_session, created["id"], "manager")
    assert updated is not None and updated["role"] == "manager"
    await db_session.commit()
    row = await db_session.scalar(select(User).where(User.email == email))
    assert row.role == "manager"

    assert await deactivate_user(db_session, created["id"]) is True
    await db_session.commit()
    await db_session.refresh(row)
    assert row.is_active is False
    # Deactivated users cannot authenticate.
    assert await authenticate_user(db_session, email, "secret123") is None


@pytest.mark.asyncio
async def test_create_duplicate_still_rejected(db_session):
    email = "persist6@example.com"
    auth_service._users_db.pop(email, None)
    await create_user(db_session, UserCreate(
        email=email, password="secret123", name="P6",
    ))
    await db_session.commit()
    with pytest.raises(ValueError, match="already exists"):
        await create_user(db_session, UserCreate(
            email=email, password="secret123", name="P6",
        ))
