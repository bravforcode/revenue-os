"""
services/sea/vault_sdk.py — Phase 5+ real Vault client.

When VAULT_ADDR is set to a real https:// URL, this module wraps
the official `hvac` Python package. When unset (the Phase 5 mock
default), services/sea/secrets.py:VaultBackend raises fail-closed
so callers fall back to EnvBackend.

The interface is deliberately thin: get_master_key() only. The
wider KV/transit surface is exposed through the same `read()`
method for future use, but is not used today.
"""
from __future__ import annotations

import os
from typing import Any, Optional


class VaultError(Exception):
    """Base for Vault client errors."""


class VaultMisconfigured(VaultError):
    """Raised when VAULT_ADDR is not a real Vault URL or the hvac
    package is missing."""


def _is_real_addr(addr: str) -> bool:
    """True iff the address looks like a real Vault server."""
    if not addr:
        return False
    if addr in ("http://localhost:8200", "http://127.0.0.1:8200"):
        return False  # dev placeholder
    return addr.startswith("https://") or addr.startswith("http://")


def _import_hvac() -> Any:
    """Lazy import the hvac package. Raises VaultMisconfigured if
    the package is not installed."""
    try:
        import hvac  # type: ignore
    except ImportError as exc:
        raise VaultMisconfigured(
            "the `hvac` Python package is not installed. Run "
            "`uv add hvac` or use EnvBackend."
        ) from exc
    return hvac


def get_vault_client(
    *, addr: Optional[str] = None, token: Optional[str] = None,
) -> Any:
    """Return a configured hvac.Client.

    Raises VaultMisconfigured when the address is the Phase 5 mock
    default or the package is missing. Callers should fall back to
    EnvBackend.
    """
    addr = addr or os.getenv("VAULT_ADDR", "").strip()
    token = token or os.getenv("VAULT_TOKEN", "").strip()
    if not _is_real_addr(addr):
        raise VaultMisconfigured(
            "VAULT_ADDR is unset or points to a dev placeholder; "
            "use EnvBackend (services/sea/secrets.py) instead."
        )
    if not token:
        raise VaultMisconfigured(
            "VAULT_TOKEN is unset. Configure AppRole auth via "
            "the standard VAULT_TOKEN env var or pass token= explicitly."
        )
    hvac = _import_hvac()
    return hvac.Client(url=addr, token=token)


def read_master_key(
    *, secret_path: str = "secret/data/graxia/sea/master", key_field: str = "master_key_b64",
) -> bytes:
    """Read the master key from Vault KV v2.

    Returns the decoded 32 bytes. Raises VaultError on any failure
    (auth, path not found, wrong key length).
    """
    import base64
    client = get_vault_client()
    # KV v2 read_secret_version returns:
    #   {"data": {"data": {"master_key_b64": "..."}, "metadata": ...}, ...}
    try:
        resp = client.secrets.kv.v2.read_secret_version(path=secret_path)
    except Exception as exc:
        raise VaultError(
            f"vault read failed for path {secret_path!r}: {exc}"
        ) from exc
    data = resp.get("data", {}).get("data", {})
    b64 = data.get(key_field, "")
    if not b64:
        raise VaultError(
            f"vault secret at {secret_path!r} has no field {key_field!r}"
        )
    try:
        key = base64.b64decode(b64)
    except Exception as exc:
        raise VaultError(f"vault key field is not valid base64: {exc}") from exc
    if len(key) != 32:
        raise VaultError(
            f"vault key is {len(key)} bytes; expected 32 for AES-256-GCM"
        )
    return key


__all__ = [
    "VaultError",
    "VaultMisconfigured",
    "get_vault_client",
    "read_master_key",
    "_is_real_addr",
]
