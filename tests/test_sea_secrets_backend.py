"""
tests/test_sea_secrets_backend.py — Phase 5 secrets backend abstraction.

Asserts:
  1. EnvBackend returns 32 bytes when ENCRYPTION_KEY is valid.
  2. EnvBackend raises SecretsBackendError when ENCRYPTION_KEY is unset.
  3. EnvBackend rejects wrong-length keys.
  4. EnvBackend rejects non-base64 input.
  5. backend_from_env() returns EnvBackend when VAULT_ADDR is unset.
  6. VaultBackend fails closed without VAULT_TOKEN.
  7. VaultBackend fails closed when no real Vault is wired.
  8. set_backend() / reset_backend() swap the active backend.
  9. get_master_key() delegates to the active backend.
"""
from __future__ import annotations

import base64
import importlib
import os

import pytest


def _reload_module():
    """Reload the module under test so env var changes take effect."""
    from revenue_os.services.sea import secrets
    importlib.reload(secrets)
    return secrets


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Strip all secrets env vars so each test starts in a known state."""
    for k in ("ENCRYPTION_KEY", "VAULT_ADDR", "VAULT_TOKEN"):
        monkeypatch.delenv(k, raising=False)
    yield


def test_env_backend_returns_32_bytes():
    """Valid base64 32-byte key -> 32 bytes out."""
    mod = _reload_module()
    key = os.urandom(32)
    os.environ["ENCRYPTION_KEY"] = base64.b64encode(key).decode()
    backend = mod.EnvBackend()
    out = backend.get_master_key()
    assert out == key
    assert len(out) == 32


def test_env_backend_raises_when_unset():
    """No ENCRYPTION_KEY -> SecretsBackendError (fail-closed)."""
    mod = _reload_module()
    backend = mod.EnvBackend()
    with pytest.raises(mod.SecretsBackendError) as exc_info:
        backend.get_master_key()
    assert "ENCRYPTION_KEY" in str(exc_info.value)


def test_env_backend_rejects_wrong_length():
    """16 bytes is the wrong size for AES-256-GCM -> raise."""
    mod = _reload_module()
    short = os.urandom(16)
    os.environ["ENCRYPTION_KEY"] = base64.b64encode(short).decode()
    backend = mod.EnvBackend()
    with pytest.raises(mod.SecretsBackendError) as exc_info:
        backend.get_master_key()
    assert "32 bytes" in str(exc_info.value)


def test_env_backend_rejects_non_base64():
    """Garbage input -> SecretsBackendError, not a stack trace."""
    mod = _reload_module()
    os.environ["ENCRYPTION_KEY"] = "not-base64-!@#$%^"
    backend = mod.EnvBackend()
    with pytest.raises(mod.SecretsBackendError) as exc_info:
        backend.get_master_key()
    assert "base64" in str(exc_info.value).lower()


def test_backend_from_env_returns_env_when_vault_unset():
    """No VAULT_ADDR -> EnvBackend (dev DB works without Vault)."""
    mod = _reload_module()
    backend = mod.backend_from_env()
    assert isinstance(backend, mod.EnvBackend)


def test_vault_backend_fails_closed_without_token():
    """VAULT_ADDR set but VAULT_TOKEN missing -> SecretsBackendError."""
    mod = _reload_module()
    os.environ["VAULT_ADDR"] = "https://vault.example.com"
    backend = mod.VaultBackend(
        vault_addr="https://vault.example.com", vault_token="",
    )
    with pytest.raises(mod.SecretsBackendError) as exc_info:
        backend.get_master_key()
    assert "VAULT_TOKEN" in str(exc_info.value)


def test_vault_backend_fails_closed_when_unwired():
    """VAULT_ADDR + VAULT_TOKEN set but real client not wired -> raise."""
    mod = _reload_module()
    backend = mod.VaultBackend(
        vault_addr="https://vault.example.com",
        vault_token="s.xyz123",
    )
    with pytest.raises(mod.SecretsBackendError) as exc_info:
        backend.get_master_key()
    assert "deferred" in str(exc_info.value).lower()


def test_set_and_reset_backend():
    """set_backend() swaps the active backend; reset_backend() restores."""
    mod = _reload_module()
    # Start with EnvBackend.
    mod.reset_backend()
    assert isinstance(mod.get_backend(), mod.EnvBackend)

    # Swap to a fake backend.
    class FakeBackend(mod.SecretsBackend):
        def get_master_key(self) -> bytes:
            return b"\x00" * 32
    fake = FakeBackend()
    mod.set_backend(fake)
    assert mod.get_backend() is fake
    assert mod.get_master_key() == b"\x00" * 32

    # Restore.
    mod.reset_backend()
    assert isinstance(mod.get_backend(), mod.EnvBackend)


def test_get_master_key_delegates_to_active_backend():
    """get_master_key() always uses the active backend (test swap)."""
    mod = _reload_module()
    key = os.urandom(32)
    os.environ["ENCRYPTION_KEY"] = base64.b64encode(key).decode()

    class StaticBackend(mod.SecretsBackend):
        def get_master_key(self) -> bytes:
            return b"\xff" * 32

    mod.set_backend(StaticBackend())
    assert mod.get_master_key() == b"\xff" * 32  # static wins

    mod.set_backend(mod.EnvBackend())
    assert mod.get_master_key() == key  # env wins
