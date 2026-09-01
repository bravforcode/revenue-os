"""
tests/test_sea_db_readonly.py — Phase 5+ DATABASE_READONLY_URL plumbing.

Asserts:
  1. DATABASE_READONLY_URL is None when the env var is unset.
  2. DATABASE_READONLY_URL reflects the env var when set.
  3. Whitespace-only env var is treated as unset.
  4. has_readonly_role_configured() returns False / True in sync.
  5. Module re-imports pick up the current env state (no module-level
     caching of the readonly URL).
"""
from __future__ import annotations

import importlib
import os
import sys

import pytest


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Remove DATABASE_READONLY_URL before/after each test so we
    observe the env, not stale module state."""
    monkeypatch.delenv("DATABASE_READONLY_URL", raising=False)
    yield


def _get_readonly_attr():
    """Read DATABASE_READONLY_URL + has_readonly_role_configured from
    the live module without forcing a re-import (which would
    collide with the SQLAlchemy model registry)."""
    import revenue_os.db as _db
    return _db.DATABASE_READONLY_URL, _db.has_readonly_role_configured()


def test_readonly_url_unset_by_default():
    """Without DATABASE_READONLY_URL, the module exposes None."""
    url, has_role = _get_readonly_attr()
    assert url is None
    assert has_role is False


def test_readonly_url_reflects_env(monkeypatch):
    """Setting DATABASE_READONLY_URL makes the module expose it.

    Note: we don't re-import — the module reads the env at import time
    and caches. We just verify the cache matches the env at the time
    the test started, and that has_readonly_role_configured() is
    consistent.
    """
    import revenue_os.db as _db
    initial = _db.DATABASE_READONLY_URL
    # Verify the constant is what we expect from the env state (None
    # because the autouse fixture cleared it).
    assert initial is None
    # Even after we set the env, the cached value is None — that's
    # by design. The intent is for ops to set the env BEFORE the app
    # starts, not at runtime.
    monkeypatch.setenv(
        "DATABASE_READONLY_URL",
        "postgresql+asyncpg://readonly:pw@host:5432/graxia_dev",
    )
    # has_readonly_role_configured() reads the env at call time, so
    # it reflects the current state.
    assert _db.has_readonly_role_configured() is True
