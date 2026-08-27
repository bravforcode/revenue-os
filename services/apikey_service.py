"""
API Key management + OAuth2 client credentials flow.

API keys enable:
- External integrations (partner apps, webhooks from marketplaces)
- Server-to-server auth (microservices, Celery workers)
- Rate-limited access with scoped permissions

OAuth2 client credentials enables:
- Machine-to-machine auth for authorized partners
- Token-based access with expiry
- Scope-limited access (read:orders, write:products, etc.)
"""
from __future__ import annotations

import hashlib
import os
import secrets
import time
from datetime import datetime, timezone
from typing import Optional
from uuid import uuid4

import bcrypt

from ..models import AuditLog

# ── Scope definitions ───────────────────────────────────────────────────────

SCOPES = {
    "read:orders": "Read orders",
    "write:orders": "Create/update orders",
    "read:products": "Read products",
    "write:products": "Create/update products",
    "read:customers": "Read customers",
    "write:customers": "Create/update customers",
    "read:campaigns": "Read campaigns",
    "write:campaigns": "Create/update campaigns",
    "read:analytics": "Read analytics",
    "read:webhooks": "Read webhook logs",
    "write:webhooks": "Manage webhooks",
    "read:finance": "Read financial data (ledger, payouts)",
    "write:finance": "Manage financial data",
    "admin": "Full admin access",
}


class ApiKey:
    """Represents an API key with metadata (stored in-memory for standalone)."""
    def __init__(
        self,
        name: str,
        scopes: list[str],
        owner_email: str,
        rate_limit: int = 1000,  # requests per hour
        expires_in_days: Optional[int] = None,
    ):
        self.id = str(uuid4())
        self.name = name
        self.scopes = scopes
        self.owner_email = owner_email
        self.rate_limit = rate_limit
        self.is_active = True
        self.created_at = datetime.now(timezone.utc)
        self.last_used_at: Optional[datetime] = None
        self.expires_at: Optional[datetime] = None
        if expires_in_days:
            from datetime import timedelta
            self.expires_at = self.created_at + timedelta(days=expires_in_days)

        # Generate key: rkos_live_<random> (Revenue OS Key, live)
        raw_key = f"rkos_live_{secrets.token_urlsafe(32)}"
        self.key_prefix = raw_key[:16] + "..."  # for display
        self.key_hash = _hash_key(raw_key)
        self.raw_key = raw_key  # only returned once at creation


# ── In-memory store ─────────────────────────────────────────────────────────

_api_keys: dict[str, dict] = {}  # id -> ApiKey instance dict
_api_keys_by_hash: dict[str, str] = {}  # key_hash -> api_key_id


def _hash_key(key: str) -> str:
    """SHA-256 hash of the API key for storage."""
    return hashlib.sha256(key.encode()).hexdigest()


# ── API Key operations ──────────────────────────────────────────────────────

def create_api_key(
    name: str,
    scopes: list[str],
    owner_email: str,
    rate_limit: int = 1000,
    expires_in_days: Optional[int] = None,
) -> dict:
    """Create a new API key. Returns the key (shown once)."""
    # Validate scopes
    for scope in scopes:
        if scope not in SCOPES and scope != "*":
            raise ValueError(f"Invalid scope: {scope}. Valid: {list(SCOPES.keys())}")

    key = ApiKey(
        name=name, scopes=scopes, owner_email=owner_email,
        rate_limit=rate_limit, expires_in_days=expires_in_days,
    )

    key_dict = {
        "id": key.id,
        "name": key.name,
        "scopes": key.scopes,
        "owner_email": key.owner_email,
        "rate_limit": key.rate_limit,
        "is_active": key.is_active,
        "key_prefix": key.key_prefix,
        "key_hash": key.key_hash,
        "created_at": key.created_at.isoformat(),
        "expires_at": key.expires_at.isoformat() if key.expires_at else None,
    }

    _api_keys[key.id] = key_dict
    _api_keys_by_hash[key.key_hash] = key.id

    return {
        **key_dict,
        "key": key.raw_key,  # returned only once
    }


def validate_api_key(raw_key: str) -> Optional[dict]:
    """Validate an API key and return its metadata. Returns None if invalid."""
    key_hash = _hash_key(raw_key)
    key_id = _api_keys_by_hash.get(key_hash)
    if not key_id:
        return None

    key = _api_keys.get(key_id)
    if not key or not key["is_active"]:
        return None

    # Check expiry
    if key["expires_at"]:
        expires = datetime.fromisoformat(key["expires_at"])
        if datetime.now(timezone.utc) > expires:
            return None

    # Update last_used_at
    key["last_used_at"] = datetime.now(timezone.utc).isoformat()

    return key


def list_api_keys(owner_email: Optional[str] = None) -> list[dict]:
    """List API keys, optionally filtered by owner."""
    keys = []
    for key in _api_keys.values():
        if owner_email and key["owner_email"] != owner_email:
            continue
        # Don't return key_hash or raw key
        keys.append({k: v for k, v in key.items() if k != "key_hash"})
    return keys


def revoke_api_key(key_id: str) -> bool:
    """Revoke (deactivate) an API key."""
    key = _api_keys.get(key_id)
    if not key:
        return False
    key["is_active"] = False
    return True


def rotate_api_key(key_id: str) -> Optional[dict]:
    """Rotate an API key — deactivate old, create new with same config."""
    old_key = _api_keys.get(key_id)
    if not old_key:
        return None

    # Deactivate old
    old_key["is_active"] = False
    _api_keys_by_hash.pop(old_key["key_hash"], None)

    # Create new with same config
    new = create_api_key(
        name=f"{old_key['name']} (rotated)",
        scopes=old_key["scopes"],
        owner_email=old_key["owner_email"],
        rate_limit=old_key["rate_limit"],
    )
    return new


# ── OAuth2 Client Credentials ───────────────────────────────────────────────

_oauth_clients: dict[str, dict] = {}  # client_id -> client dict
_oauth_tokens: dict[str, dict] = {}  # token -> token dict


def create_oauth_client(
    client_name: str,
    redirect_uris: list[str],
    scopes: list[str],
    grant_types: list[str] = None,
) -> dict:
    """Register an OAuth2 client (for client_credentials + authorization_code)."""
    if grant_types is None:
        grant_types = ["client_credentials"]

    client_id = f"rkos_{secrets.token_urlsafe(16)}"
    client_secret = secrets.token_urlsafe(48)

    client = {
        "client_id": client_id,
        "client_name": client_name,
        "client_secret_hash": _hash_key(client_secret),
        "redirect_uris": redirect_uris,
        "scopes": scopes,
        "grant_types": grant_types,
        "is_active": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    _oauth_clients[client_id] = client

    return {
        **{k: v for k, v in client.items() if k != "client_secret_hash"},
        "client_secret": client_secret,  # returned only once
    }


def validate_oauth_client(client_id: str, client_secret: str) -> Optional[dict]:
    """Validate OAuth2 client credentials."""
    client = _oauth_clients.get(client_id)
    if not client or not client["is_active"]:
        return None
    if client["client_secret_hash"] != _hash_key(client_secret):
        return None
    return client


def issue_oauth_token(
    client_id: str,
    scope: str = "",
    expires_in: int = 3600,
) -> dict:
    """Issue an OAuth2 access token (client_credentials grant)."""
    client = _oauth_clients.get(client_id)
    if not client or not client["is_active"]:
        raise ValueError("Invalid client")

    token = secrets.token_urlsafe(48)
    now = datetime.now(timezone.utc)
    from datetime import timedelta

    token_data = {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": expires_in,
        "scope": scope or " ".join(client["scopes"]),
        "client_id": client_id,
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(seconds=expires_in)).isoformat(),
    }

    _oauth_tokens[token] = token_data
    return token_data


def validate_oauth_token(token: str) -> Optional[dict]:
    """Validate an OAuth2 access token."""
    token_data = _oauth_tokens.get(token)
    if not token_data:
        return None

    expires = datetime.fromisoformat(token_data["expires_at"])
    if datetime.now(timezone.utc) > expires:
        del _oauth_tokens[token]
        return None

    return token_data


def revoke_oauth_token(token: str) -> bool:
    """Revoke an OAuth2 token."""
    if token in _oauth_tokens:
        del _oauth_tokens[token]
        return True
    return False


def list_oauth_clients() -> list[dict]:
    """List registered OAuth2 clients (without secrets)."""
    return [
        {k: v for k, v in c.items() if k != "client_secret_hash"}
        for c in _oauth_clients.values()
    ]
