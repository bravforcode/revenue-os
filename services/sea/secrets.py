"""
services/sea/secrets.py — Phase 5 secrets backend abstraction.

This module defines a tiny, swappable interface for the "master secret"
that AES-GCM (services/sea/pii_quarantine_service.py) currently reads
from the ENCRYPTION_KEY env var. The interface is deliberately small:

    get_master_key() -> bytes   # 32 bytes for AES-256-GCM

Backends:
  - EnvBackend: reads ENCRYPTION_KEY (Phase 1-2 default; works without
    any external service).
  - VaultBackend (deferred): wraps hvac.Client + transit/secret API.

Why a backend abstraction now?
  - Phase 1+ already meets the spec ("AES-GCM app-level encryption
    until Phase 3+ migrates to Vault") but the swap point is buried
    inside pii_quarantine_service._get_master_key(). By extracting it
    we let tests inject a deterministic fake AND let Phase 5+ wire a
    real Vault client with zero call-site changes.
  - Per HR_10 / spec L229-239, the master MUST NOT touch PII directly
    (per-record keys via HKDF). This module preserves that contract
    regardless of backend.

Mock mode (no VAULT_ADDR set): defaults to EnvBackend. The dev DB works
end-to-end without a Vault server.
"""
from __future__ import annotations

import base64
import os
from abc import ABC, abstractmethod
from typing import Optional


class SecretsBackend(ABC):
    """Abstract base for the master-key backend."""

    @abstractmethod
    def get_master_key(self) -> bytes:
        """Return 32 bytes (AES-256 key). Raise on misconfiguration."""


class SecretsBackendError(RuntimeError):
    """Raised when the configured backend cannot supply a master key."""


class EnvBackend(SecretsBackend):
    """Reads ENCRYPTION_KEY from the environment.

    Format: base64-encoded 32 raw bytes (matches the format already used
    in services/sea/pii_quarantine_service.py:_get_master_key()).
    """

    def __init__(self, env_var: str = "ENCRYPTION_KEY") -> None:
        self._env_var = env_var

    def get_master_key(self) -> bytes:
        raw = os.getenv(self._env_var, "").strip()
        if not raw:
            raise SecretsBackendError(
                f"{self._env_var} is unset; cannot derive master key. "
                f"Generate with: python -c \"import os, base64; "
                f"print(base64.b64encode(os.urandom(32)).decode())\""
            )
        try:
            key = base64.b64decode(raw)
        except Exception as exc:
            raise SecretsBackendError(
                f"{self._env_var} must be base64-encoded: {exc}"
            ) from exc
        if len(key) != 32:
            raise SecretsBackendError(
                f"{self._env_var} must decode to 32 bytes, got {len(key)}"
            )
        return key


class VaultBackend(SecretsBackend):
    """Phase 5+ stub for HashiCorp Vault transit/secret backend.

    NOT YET WIRED. When the Vault server is provisioned (Phase 5+
    deferred infra), this class will:
      - Connect to VAULT_ADDR (e.g. https://vault.graxia.local:8200).
      - Authenticate via VAULT_TOKEN (or AppRole in production).
      - Read `secret/data/graxia/sea/master` -> base64-decode -> 32 bytes.

    For now, instantiating VaultBackend WITHOUT a real VAULT_ADDR raises
    SecretsBackendError so callers can fail-closed at startup.
    """

    def __init__(self, vault_addr: str, vault_token: str,
                 secret_path: str = "secret/data/graxia/sea/master") -> None:
        self._addr = vault_addr
        self._token = vault_token
        self._path = secret_path

    def get_master_key(self) -> bytes:
        if not self._addr or not self._token:
            raise SecretsBackendError(
                "VaultBackend is configured but VAULT_ADDR or VAULT_TOKEN "
                "is missing. Set both env vars or unset VAULT_ADDR to fall "
                "back to EnvBackend."
            )
        # Phase 5+ real implementation deferred:
        #   import hvac
        #   client = hvac.Client(url=self._addr, token=self._token)
        #   resp = client.secrets.kv.v2.read_secret_version(path=...)
        #   raw = base64.b64decode(resp["data"]["data"]["master_key_b64"])
        #   return raw
        raise SecretsBackendError(
            "Real Vault backend is deferred until VAULT_ADDR points at a "
            "provisioned Vault server (see KNOWN_DEBT.md Phase 5+)."
        )


# Process-singleton backend. Tests can override via set_backend().
_BACKEND: SecretsBackend = EnvBackend()


def get_backend() -> SecretsBackend:
    """Return the active secrets backend (default: EnvBackend)."""
    return _BACKEND


def set_backend(backend: SecretsBackend) -> None:
    """Replace the active backend. Test helper; not for production use."""
    global _BACKEND
    _BACKEND = backend


def reset_backend() -> None:
    """Reset to the default EnvBackend. Test helper."""
    global _BACKEND
    _BACKEND = EnvBackend()


def get_master_key() -> bytes:
    """Convenience: delegate to the active backend. Returns 32 bytes."""
    return get_backend().get_master_key()


def backend_from_env() -> SecretsBackend:
    """Factory: pick VaultBackend if VAULT_ADDR is set, else EnvBackend.

    A placeholder VAULT_ADDR like "http://localhost:8200" is still
    considered "set" (caller can override after construction); an empty
    string or unset var returns EnvBackend so the dev DB works without
    a Vault server.
    """
    addr = os.getenv("VAULT_ADDR", "").strip()
    if not addr:
        return EnvBackend()
    return VaultBackend(
        vault_addr=addr,
        vault_token=os.getenv("VAULT_TOKEN", "").strip(),
    )


__all__ = [
    "SecretsBackend",
    "SecretsBackendError",
    "EnvBackend",
    "VaultBackend",
    "get_backend",
    "set_backend",
    "reset_backend",
    "get_master_key",
    "backend_from_env",
]
