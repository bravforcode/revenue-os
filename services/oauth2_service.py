"""
OAuth2 Authorization Code with PKCE Flow
=========================================
RFC 7636 — Proof Key for Code Exchange

Flow:
  1. Client generates code_verifier (43-128 chars) + code_challenge = SHA256(code_verifier)
  2. Client redirects user to /oauth/authorize?client_id=...&code_challenge=...&code_challenge_method=S256
  3. User authenticates + consents
  4. Server redirects back with ?code=...
  5. Client exchanges code + code_verifier at /oauth/token
  6. Server verifies SHA256(code_verifier) == stored code_challenge → issues tokens

Security:
  - code_verifier never stored — only the hash (code_challenge)
  - Authorization codes expire in 10 minutes, single-use
  - PKCE required for all public clients (SPA, mobile, CLI)
  - Confidential clients (server-to-server) can skip PKCE but must use client_secret
"""
from __future__ import annotations

import base64
import hashlib
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

import structlog
from pydantic import BaseModel

from ..services.auth_service import (
    create_access_token,
    create_refresh_token,
    decode_token,
    hash_password,
    verify_password,
    _users_db,
)

logger = structlog.get_logger()

# ── PKCE helpers ───────────────────────────────────────────────────────────

def generate_code_verifier(length: int = 64) -> str:
    """Generate a cryptographically random code verifier (RFC 7636 §4.1)."""
    return secrets.token_urlsafe(length)[:length]


def compute_code_challenge(verifier: str) -> str:
    """Compute S256 code challenge from verifier (RFC 7636 §4.2)."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


# ── Authorization code store ───────────────────────────────────────────────

class AuthorizationCode:
    """Represents a pending OAuth2 authorization code."""
    def __init__(
        self,
        code: str,
        client_id: str,
        user_id: str,
        redirect_uri: str,
        scope: str,
        code_challenge: Optional[str] = None,
        code_challenge_method: str = "S256",
    ):
        self.code = code
        self.client_id = client_id
        self.user_id = user_id
        self.redirect_uri = redirect_uri
        self.scope = scope
        self.code_challenge = code_challenge
        self.code_challenge_method = code_challenge_method
        self.used = False
        self.created_at = datetime.now(timezone.utc)
        self.expires_at = self.created_at + timedelta(minutes=10)


# In-memory stores
_auth_codes: dict[str, AuthorizationCode] = {}  # code -> AuthorizationCode
_oauth_clients_registry: dict[str, dict] = {}  # client_id -> client config
_pending_consents: dict[str, dict] = {}  # state -> consent request params


class OAuthClient(BaseModel):
    client_id: str
    client_name: str
    redirect_uris: list[str]
    scopes: list[str]
    is_confidential: bool = False  # True = can use client_secret, no PKCE required


# ── Client registration ────────────────────────────────────────────────────

def register_oauth_client(
    client_name: str,
    redirect_uris: list[str],
    scopes: list[str],
    is_confidential: bool = False,
) -> dict:
    """Register an OAuth2 client application. Returns client credentials."""
    client_id = f"rkos_cli_{secrets.token_urlsafe(16)}"
    client_secret = secrets.token_urlsafe(48) if is_confidential else None

    client = {
        "client_id": client_id,
        "client_name": client_name,
        "client_secret_hash": hash_password(client_secret) if client_secret else None,
        "redirect_uris": redirect_uris,
        "scopes": scopes,
        "is_confidential": is_confidential,
        "is_active": True,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    _oauth_clients_registry[client_id] = client

    result = {
        "client_id": client_id,
        "client_name": client_name,
        "redirect_uris": redirect_uris,
        "scopes": scopes,
        "is_confidential": is_confidential,
    }
    if client_secret:
        result["client_secret"] = client_secret  # shown once

    logger.info("oauth_client_registered", client_id=client_id, name=client_name)
    return result


def validate_client(client_id: str) -> Optional[dict]:
    """Validate a registered OAuth2 client."""
    client = _oauth_clients_registry.get(client_id)
    if client and client["is_active"]:
        return client
    return None


def validate_client_secret(client_id: str, client_secret: str) -> bool:
    """Validate client_secret for confidential clients."""
    client = _oauth_clients_registry.get(client_id)
    if not client or not client["is_active"]:
        return False
    if not client.get("client_secret_hash"):
        return False
    return verify_password(client_secret, client["client_secret_hash"])


# ── Authorization endpoint ─────────────────────────────────────────────────

class AuthorizationRequest(BaseModel):
    response_type: str  # must be "code"
    client_id: str
    redirect_uri: str
    scope: str = "read"
    state: str  # CSRF protection — must be validated
    code_challenge: Optional[str] = None
    code_challenge_method: str = "S256"  # only S256 supported


class AuthorizationResponse(BaseModel):
    code: str
    state: str


def validate_authorization_request(params: AuthorizationRequest) -> Optional[str]:
    """Validate an authorization request. Returns error message or None if valid."""
    if params.response_type != "code":
        return "unsupported_response_type"

    client = validate_client(params.client_id)
    if not client:
        return "invalid_client"

    if params.redirect_uri not in client["redirect_uris"]:
        return "invalid_redirect_uri"

    # PKCE is required for public clients
    if not client["is_confidential"]:
        if not params.code_challenge:
            return "code_challenge_required"
        if params.code_challenge_method != "S256":
            return "unsupported_code_challenge_method"

    return None


def create_authorization_code(
    client_id: str,
    user_id: str,
    redirect_uri: str,
    scope: str,
    code_challenge: Optional[str] = None,
    code_challenge_method: str = "S256",
) -> str:
    """Create and store an authorization code. Returns the code string."""
    code = secrets.token_urlsafe(32)

    auth_code = AuthorizationCode(
        code=code,
        client_id=client_id,
        user_id=user_id,
        redirect_uri=redirect_uri,
        scope=scope,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
    )

    _auth_codes[code] = auth_code
    logger.info("oauth_auth_code_created", client_id=client_id, user_id=user_id)
    return code


# ── Token endpoint ─────────────────────────────────────────────────────────

class TokenExchangeRequest(BaseModel):
    grant_type: str  # "authorization_code"
    code: str
    redirect_uri: str
    client_id: str
    client_secret: Optional[str] = None  # for confidential clients
    code_verifier: Optional[str] = None  # for PKCE


def exchange_code_for_tokens(params: TokenExchangeRequest) -> Optional[dict]:
    """Exchange an authorization code for tokens.

    Returns token dict or None if invalid.
    """
    if params.grant_type != "authorization_code":
        return None

    auth_code = _auth_codes.get(params.code)
    if not auth_code:
        logger.warning("oauth_invalid_code", code_prefix=params.code[:8])
        return None

    # Check expiry
    if datetime.now(timezone.utc) > auth_code.expires_at:
        del _auth_codes[params.code]
        logger.warning("oauth_expired_code", code_prefix=params.code[:8])
        return None

    # Check single-use
    if auth_code.used:
        del _auth_codes[params.code]
        logger.warning("oauth_reuse_code", code_prefix=params.code[:8])
        return None

    # Validate client
    if auth_code.client_id != params.client_id:
        logger.warning("oauth_code_client_mismatch", expected=auth_code.client_id, got=params.client_id)
        return None

    # Validate redirect_uri
    if auth_code.redirect_uri != params.redirect_uri:
        return None

    # PKCE verification
    client = validate_client(params.client_id)
    if not client:
        return None

    if auth_code.code_challenge:
        if not params.code_verifier:
            logger.warning("oauth_pkce_verifier_missing", client_id=params.client_id)
            return None
        if len(params.code_verifier) < 43 or len(params.code_verifier) > 128:
            return None
        computed_challenge = compute_code_challenge(params.code_verifier)
        if not secrets.compare_digest(computed_challenge, auth_code.code_challenge):
            logger.warning("oauth_pkce_verification_failed", client_id=params.client_id)
            return None
    elif not client["is_confidential"]:
        # Public client without PKCE — reject
        return None

    # Client secret validation for confidential clients
    if client["is_confidential"]:
        if not params.client_secret:
            return None
        if not validate_client_secret(params.client_id, params.client_secret):
            return None

    # Mark code as used
    auth_code.used = True

    # Look up user
    user = _users_db.get(auth_code.user_id) or _find_user_by_id(auth_code.user_id)
    if not user:
        return None

    # Issue tokens
    access_token = create_access_token(user["id"], user["email"], user["role"])
    refresh_token = create_refresh_token(user["id"], user["email"], user["role"])

    # Cleanup
    del _auth_codes[params.code]

    logger.info("oauth_token_issued", client_id=params.client_id, user_id=user["id"])

    return {
        "access_token": access_token,
        "refresh_token": refresh_token,
        "token_type": "Bearer",
        "expires_in": 1800,
        "scope": auth_code.scope,
    }


def _find_user_by_id(user_id: str) -> Optional[dict]:
    """Find user by ID in the in-memory user store."""
    for user in _users_db.values():
        if user.get("id") == user_id:
            return user
    return None


# ── Consent helpers ────────────────────────────────────────────────────────

def store_pending_consent(
    state: str,
    client_id: str,
    redirect_uri: str,
    scope: str,
    code_challenge: Optional[str] = None,
    code_challenge_method: str = "S256",
) -> None:
    """Store consent request params before redirecting to login."""
    _pending_consents[state] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "scope": scope,
        "code_challenge": code_challenge,
        "code_challenge_method": code_challenge_method,
    }


def get_pending_consent(state: str) -> Optional[dict]:
    """Retrieve and consume pending consent params."""
    return _pending_consents.pop(state, None)


# ── Token introspection (RFC 7662) ────────────────────────────────────────

def introspect_token(token: str) -> Optional[dict]:
    """Introspect an access token — returns claims if valid."""
    payload = decode_token(token)
    if not payload:
        return None
    if payload.get("type") != "access":
        return None
    return {
        "active": True,
        "sub": payload.get("sub"),
        "email": payload.get("email"),
        "role": payload.get("role"),
        "scope": "read write",
        "exp": payload.get("exp"),
        "iat": payload.get("iat"),
        "jti": payload.get("jti"),
    }


# ── Token revocation (RFC 7009) ───────────────────────────────────────────

_revoked_tokens: set[str] = set()


def revoke_token(token: str) -> bool:
    """Revoke an access or refresh token by JTI."""
    payload = decode_token(token)
    if not payload:
        return False
    jti = payload.get("jti")
    if jti:
        _revoked_tokens.add(jti)
        logger.info("oauth_token_revoked", jti=jti)
        return True
    return False


def is_token_revoked(token: str) -> bool:
    """Check if a token has been revoked."""
    payload = decode_token(token)
    if not payload:
        return False
    return payload.get("jti", "") in _revoked_tokens
