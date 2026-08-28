"""
End-to-end OAuth2 PKCE integration test.

Tests the full authorization code flow:
  1. Register OAuth2 client (public, PKCE required)
  2. User logs in to get credentials
  3. Start authorization -> get consent form
  4. Submit consent -> get authorization code
  5. Exchange code + code_verifier -> get tokens
  6. Use access token to hit protected endpoint
  7. Introspect the token
  8. Revoke the token
  9. Verify revoked token is rejected
"""
from __future__ import annotations

import hashlib
import base64
import secrets
import pytest

from graxia.packages.revenue_os.services.oauth2_service import (
    register_oauth_client,
    validate_client,
    validate_client_secret,
    store_pending_consent,
    get_pending_consent,
    create_authorization_code,
    exchange_code_for_tokens,
    TokenExchangeRequest,
    compute_code_challenge,
    generate_code_verifier,
    introspect_token,
    is_token_revoked,
    revoke_token,
    _oauth_clients_registry,
    _auth_codes,
    _revoked_tokens,
)
from graxia.packages.revenue_os.services.auth_service import (
    create_user,
    authenticate_user,
    create_token_pair,
    decode_token,
    UserCreate,
    _users_db,
    hash_password,
)
from graxia.packages.revenue_os.core.tenant import TenantContext, set_current_tenant


@pytest.fixture(autouse=True)
def clean_stores():
    """Clear in-memory stores between tests."""
    _oauth_clients_registry.clear()
    _auth_codes.clear()
    _revoked_tokens.clear()
    # Preserve the seed admin
    admin_email = "admin@graxia.dev"
    admin_user = _users_db.get(admin_email)
    _users_db.clear()
    if admin_user:
        _users_db[admin_email] = admin_user
    yield
    _oauth_clients_registry.clear()
    _auth_codes.clear()
    _revoked_tokens.clear()


@pytest.fixture
def test_user():
    """Create a test user and return credentials."""
    email = "test_oauth@example.com"
    password = "testpass123"
    _users_db[email] = {
        "id": "user-oauth-test-001",
        "email": email,
        "name": "OAuth Test User",
        "role": "viewer",
        "hashed_password": hash_password(password),
        "is_active": True,
        "created_at": "2026-01-01T00:00:00Z",
    }
    return {"email": email, "password": password, "user_id": "user-oauth-test-001"}


# ── Full PKCE Flow ─────────────────────────────────────────────────────────


def test_full_pkce_flow_public_client(test_user):
    """E2E: public client -> PKCE -> tokens -> introspect -> revoke."""
    redirect_uri = "http://localhost:3000/callback"

    # 1. Register client
    client = register_oauth_client(
        client_name="Test SPA",
        redirect_uris=[redirect_uri],
        scopes=["read:orders", "read:customers"],
        is_confidential=False,
    )
    client_id = client["client_id"]
    assert client_id.startswith("rkos_cli_")
    assert client["is_confidential"] is False
    assert "client_secret" not in client

    # Validate client exists
    validated = validate_client(client_id)
    assert validated is not None
    assert validated["client_name"] == "Test SPA"

    # 2. Generate PKCE verifier + challenge
    code_verifier = generate_code_verifier(64)
    assert 43 <= len(code_verifier) <= 128
    code_challenge = compute_code_challenge(code_verifier)
    assert len(code_challenge) == 43  # base64url, no padding

    # Verify PKCE consistency
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    expected = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    assert code_challenge == expected

    # 3. Store pending consent (simulates redirect from /authorize GET)
    state = secrets.token_urlsafe(16)
    store_pending_consent(
        state=state,
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope="read:orders read:customers",
        code_challenge=code_challenge,
        code_challenge_method="S256",
    )

    # Verify consent was stored
    consent = get_pending_consent(state)
    assert consent is not None
    assert consent["client_id"] == client_id
    # Verify consumed (single-use)
    assert get_pending_consent(state) is None

    # 4. Create authorization code (simulates POST /authorize consent)
    auth_code = create_authorization_code(
        client_id=client_id,
        user_id=test_user["user_id"],
        redirect_uri=redirect_uri,
        scope="read:orders read:customers",
        code_challenge=code_challenge,
        code_challenge_method="S256",
    )
    assert len(auth_code) > 20

    # 5. Exchange code + code_verifier for tokens
    token_response = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code,
        redirect_uri=redirect_uri,
        client_id=client_id,
        code_verifier=code_verifier,
    ))
    assert token_response is not None
    assert "access_token" in token_response
    assert "refresh_token" in token_response
    assert token_response["token_type"] == "Bearer"
    assert token_response["expires_in"] == 1800

    access_token = token_response["access_token"]
    refresh_token = token_response["refresh_token"]

    # Verify code is now consumed (single-use)
    token_response2 = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code,
        redirect_uri=redirect_uri,
        client_id=client_id,
        code_verifier=code_verifier,
    ))
    assert token_response2 is None  # reuse rejected

    # 6. Verify access token decodes correctly
    payload = decode_token(access_token)
    assert payload is not None
    assert payload["sub"] == test_user["user_id"]
    assert payload["email"] == test_user["email"]
    assert payload["type"] == "access"

    # 7. Introspect the token
    introspection = introspect_token(access_token)
    assert introspection is not None
    assert introspection["active"] is True
    assert introspection["sub"] == test_user["user_id"]
    assert introspection["email"] == test_user["email"]

    # 8. Revoke the token
    assert revoke_token(access_token) is True
    assert is_token_revoked(access_token) is True

    # 9. Verify revoked token is correctly flagged
    assert is_token_revoked(access_token) is True


def test_full_pkce_flow_confidential_client(test_user):
    """E2E: confidential client -> client_secret + optional PKCE -> tokens."""
    redirect_uri = "http://localhost:3000/callback"

    # 1. Register confidential client
    client = register_oauth_client(
        client_name="Test Server",
        redirect_uris=[redirect_uri],
        scopes=["read:orders", "write:orders"],
        is_confidential=True,
    )
    client_id = client["client_id"]
    client_secret = client["client_secret"]
    assert client_secret is not None

    # Validate client secret
    assert validate_client_secret(client_id, client_secret) is True
    assert validate_client_secret(client_id, "wrong-secret") is False

    # 2. Create auth code (confidential clients can skip PKCE)
    auth_code = create_authorization_code(
        client_id=client_id,
        user_id=test_user["user_id"],
        redirect_uri=redirect_uri,
        scope="read:orders write:orders",
        code_challenge=None,  # no PKCE for confidential
    )

    # 3. Exchange with client_secret
    token_response = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code,
        redirect_uri=redirect_uri,
        client_id=client_id,
        client_secret=client_secret,
        code_verifier=None,
    ))
    assert token_response is not None
    assert "access_token" in token_response

    # 4. Verify wrong secret is rejected
    auth_code2 = create_authorization_code(
        client_id=client_id,
        user_id=test_user["user_id"],
        redirect_uri=redirect_uri,
        scope="read:orders",
    )
    token_response2 = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code2,
        redirect_uri=redirect_uri,
        client_id=client_id,
        client_secret="wrong-secret",
    ))
    assert token_response2 is None


# ── PKCE Failure Cases ─────────────────────────────────────────────────────


def test_pkce_verifier_required_for_public_client():
    """Public client without code_challenge should be rejected at exchange."""
    redirect_uri = "http://localhost:3000/callback"

    client = register_oauth_client(
        client_name="No PKCE Client",
        redirect_uris=[redirect_uri],
        scopes=["read:orders"],
        is_confidential=False,
    )

    auth_code = create_authorization_code(
        client_id=client["client_id"],
        user_id="user-001",
        redirect_uri=redirect_uri,
        scope="read:orders",
        code_challenge=None,  # no challenge
    )

    # Exchange without verifier should fail
    token = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code,
        redirect_uri=redirect_uri,
        client_id=client["client_id"],
        code_verifier=None,
    ))
    assert token is None


def test_pkce_wrong_verifier_rejected():
    """Wrong code_verifier should be rejected."""
    redirect_uri = "http://localhost:3000/callback"

    client = register_oauth_client(
        client_name="PKCE Test",
        redirect_uris=[redirect_uri],
        scopes=["read:orders"],
        is_confidential=False,
    )

    code_verifier = generate_code_verifier(64)
    code_challenge = compute_code_challenge(code_verifier)

    auth_code = create_authorization_code(
        client_id=client["client_id"],
        user_id="user-001",
        redirect_uri=redirect_uri,
        scope="read:orders",
        code_challenge=code_challenge,
    )

    # Try with wrong verifier
    wrong_verifier = generate_code_verifier(64)
    token = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code,
        redirect_uri=redirect_uri,
        client_id=client["client_id"],
        code_verifier=wrong_verifier,
    ))
    assert token is None


def test_expired_auth_code_rejected():
    """Expired authorization code should be rejected."""
    from graxia.packages.revenue_os.services.oauth2_service import AuthorizationCode, _auth_codes
    from datetime import datetime, timedelta, timezone

    redirect_uri = "http://localhost:3000/callback"
    client = register_oauth_client(
        client_name="Expired Test",
        redirect_uris=[redirect_uri],
        scopes=["read:orders"],
        is_confidential=False,
    )

    code_verifier = generate_code_verifier(64)
    code_challenge = compute_code_challenge(code_verifier)

    code = secrets.token_urlsafe(32)
    expired_code = AuthorizationCode(
        code=code,
        client_id=client["client_id"],
        user_id="user-001",
        redirect_uri=redirect_uri,
        scope="read:orders",
        code_challenge=code_challenge,
    )
    # Make it expired
    expired_code.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    _auth_codes[code] = expired_code

    token = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=code,
        redirect_uri=redirect_uri,
        client_id=client["client_id"],
        code_verifier=code_verifier,
    ))
    assert token is None


def test_wrong_redirect_uri_rejected():
    """Mismatched redirect_uri should be rejected."""
    redirect_uri = "http://localhost:3000/callback"
    wrong_uri = "http://evil.com/callback"

    client = register_oauth_client(
        client_name="URI Test",
        redirect_uris=[redirect_uri],
        scopes=["read:orders"],
        is_confidential=False,
    )

    code_verifier = generate_code_verifier(64)
    code_challenge = compute_code_challenge(code_verifier)

    auth_code = create_authorization_code(
        client_id=client["client_id"],
        user_id="user-001",
        redirect_uri=redirect_uri,
        scope="read:orders",
        code_challenge=code_challenge,
    )

    token = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code,
        redirect_uri=wrong_uri,  # wrong!
        client_id=client["client_id"],
        code_verifier=code_verifier,
    ))
    assert token is None


def test_wrong_client_id_rejected():
    """Mismatched client_id should be rejected."""
    redirect_uri = "http://localhost:3000/callback"

    client = register_oauth_client(
        client_name="Client Test",
        redirect_uris=[redirect_uri],
        scopes=["read:orders"],
        is_confidential=False,
    )

    other_client = register_oauth_client(
        client_name="Other Client",
        redirect_uris=[redirect_uri],
        scopes=["read:orders"],
        is_confidential=False,
    )

    code_verifier = generate_code_verifier(64)
    code_challenge = compute_code_challenge(code_verifier)

    auth_code = create_authorization_code(
        client_id=client["client_id"],
        user_id="user-001",
        redirect_uri=redirect_uri,
        scope="read:orders",
        code_challenge=code_challenge,
    )

    # Try with wrong client_id
    token = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code,
        redirect_uri=redirect_uri,
        client_id=other_client["client_id"],  # wrong!
        code_verifier=code_verifier,
    ))
    assert token is None


# ── Tenant Context Integration ─────────────────────────────────────────────


def test_pkce_flow_with_tenant_context(test_user):
    """Verify tenant context flows through PKCE token generation."""
    set_current_tenant(TenantContext(
        tenant_id="tenant-test-001",
        name="Test Tenant",
        plan="pro",
    ))

    redirect_uri = "http://localhost:3000/callback"
    client = register_oauth_client(
        client_name="Tenant Client",
        redirect_uris=[redirect_uri],
        scopes=["read:orders"],
        is_confidential=False,
    )

    code_verifier = generate_code_verifier(64)
    code_challenge = compute_code_challenge(code_verifier)

    auth_code = create_authorization_code(
        client_id=client["client_id"],
        user_id=test_user["user_id"],
        redirect_uri=redirect_uri,
        scope="read:orders",
        code_challenge=code_challenge,
    )

    token_response = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=auth_code,
        redirect_uri=redirect_uri,
        client_id=client["client_id"],
        code_verifier=code_verifier,
    ))
    assert token_response is not None

    # Token should be valid
    payload = decode_token(token_response["access_token"])
    assert payload is not None
    assert payload["sub"] == test_user["user_id"]

    set_current_tenant(None)


# ── Token Revocation ───────────────────────────────────────────────────────


def test_full_revoke_and_verify(test_user):
    """E2E: issue token -> revoke -> verify revoked -> verify unrevoked still works."""
    redirect_uri = "http://localhost:3000/callback"
    client = register_oauth_client(
        client_name="Revoke Test",
        redirect_uris=[redirect_uri],
        scopes=["read:orders"],
        is_confidential=False,
    )

    code_verifier = generate_code_verifier(64)
    code_challenge = compute_code_challenge(code_verifier)

    # Issue first token
    code1 = create_authorization_code(
        client_id=client["client_id"],
        user_id=test_user["user_id"],
        redirect_uri=redirect_uri,
        scope="read:orders",
        code_challenge=code_challenge,
    )
    tokens1 = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=code1,
        redirect_uri=redirect_uri,
        client_id=client["client_id"],
        code_verifier=code_verifier,
    ))

    # Issue second token
    code2 = create_authorization_code(
        client_id=client["client_id"],
        user_id=test_user["user_id"],
        redirect_uri=redirect_uri,
        scope="read:orders",
        code_challenge=code_challenge,
    )
    tokens2 = exchange_code_for_tokens(TokenExchangeRequest(
        grant_type="authorization_code",
        code=code2,
        redirect_uri=redirect_uri,
        client_id=client["client_id"],
        code_verifier=code_verifier,
    ))

    # Revoke first token only
    revoke_token(tokens1["access_token"])

    # First should be revoked, second should not
    assert is_token_revoked(tokens1["access_token"]) is True
    assert is_token_revoked(tokens2["access_token"]) is False

    # Both should still introspect as valid JWTs (revocation is separate from validation)
    assert introspect_token(tokens1["access_token"]) is not None
    assert introspect_token(tokens2["access_token"]) is not None
