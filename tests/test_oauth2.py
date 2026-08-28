"""
Tests for OAuth2 PKCE authorization code flow.
"""
from __future__ import annotations

import base64
import hashlib
import time
import pytest
from unittest.mock import patch

from graxia.packages.revenue_os.services.oauth2_service import (
    compute_code_challenge,
    generate_code_verifier,
    register_oauth_client,
    validate_client,
    validate_client_secret,
    validate_authorization_request,
    create_authorization_code,
    exchange_code_for_tokens,
    introspect_token,
    revoke_token,
    is_token_revoked,
    store_pending_consent,
    get_pending_consent,
    AuthorizationRequest,
    TokenExchangeRequest,
    _auth_codes,
    _oauth_clients_registry,
    _pending_consents,
    _revoked_tokens,
)
from graxia.packages.revenue_os.services.auth_service import (
    _users_db,
    _seed_admin,
    create_access_token,
)


@pytest.fixture(autouse=True)
def _clean_oauth_stores():
    """Clean in-memory stores between tests."""
    _auth_codes.clear()
    _oauth_clients_registry.clear()
    _pending_consents.clear()
    _revoked_tokens.clear()
    yield
    _auth_codes.clear()
    _oauth_clients_registry.clear()
    _pending_consents.clear()
    _revoked_tokens.clear()


class TestPKCEHelpers:
    """Test PKCE code challenge/verifier computation."""

    def test_generate_code_verifier_length(self):
        verifier = generate_code_verifier(64)
        assert len(verifier) == 64

    def test_generate_code_verifier_custom_length(self):
        verifier = generate_code_verifier(128)
        assert len(verifier) == 128

    def test_generate_code_verifier_urlsafe(self):
        """Verifiers should only contain URL-safe characters."""
        for _ in range(100):
            verifier = generate_code_verifier(64)
            # URL-safe base64: [A-Za-z0-9_-]
            assert all(c.isalnum() or c in "-_" for c in verifier)

    def test_generate_code_verifier_unique(self):
        """Two verifiers should be different."""
        v1 = generate_code_verifier(64)
        v2 = generate_code_verifier(64)
        assert v1 != v2

    def test_compute_code_challenge_matches_sha256(self):
        """Challenge should equal SHA256(verifier) base64url-encoded."""
        verifier = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
        expected = hashlib.sha256(verifier.encode("ascii")).digest()
        expected_b64 = base64.urlsafe_b64encode(expected).rstrip(b"=").decode("ascii")
        challenge = compute_code_challenge(verifier)
        assert challenge == expected_b64

    def test_compute_code_challenge_deterministic(self):
        """Same verifier always produces same challenge."""
        v = "test_verifier_string_that_is_long_enough_43chars!!!"
        c1 = compute_code_challenge(v)
        c2 = compute_code_challenge(v)
        assert c1 == c2

    def test_pkce_roundtrip(self):
        """Full PKCE roundtrip: generate verifier -> compute challenge -> verify."""
        verifier = generate_code_verifier(64)
        challenge = compute_code_challenge(verifier)

        # Verify that the challenge matches
        digest = hashlib.sha256(verifier.encode("ascii")).digest()
        computed = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        assert computed == challenge


class TestClientRegistration:
    """Test OAuth2 client registration."""

    def test_register_public_client(self):
        result = register_oauth_client(
            client_name="Test App",
            redirect_uris=["https://example.com/callback"],
            scopes=["read", "write"],
            is_confidential=False,
        )
        assert "client_id" in result
        assert result["client_name"] == "Test App"
        assert result["is_confidential"] is False
        assert "client_secret" not in result  # Public clients don't get a secret
        assert result["scopes"] == ["read", "write"]

    def test_register_confidential_client(self):
        result = register_oauth_client(
            client_name="Server App",
            redirect_uris=["https://server.example.com/callback"],
            scopes=["read"],
            is_confidential=True,
        )
        assert "client_secret" in result
        assert result["is_confidential"] is True
        # Secret should NOT be stored in plaintext
        client = _oauth_clients_registry[result["client_id"]]
        assert client["client_secret_hash"] is not None

    def test_validate_client_registered(self):
        result = register_oauth_client(
            client_name="Test",
            redirect_uris=["https://example.com"],
            scopes=["read"],
        )
        client = validate_client(result["client_id"])
        assert client is not None
        assert client["client_name"] == "Test"

    def test_validate_client_unknown(self):
        assert validate_client("nonexistent") is None

    def test_validate_client_secret_correct(self):
        result = register_oauth_client(
            client_name="Conf",
            redirect_uris=["https://example.com"],
            scopes=["read"],
            is_confidential=True,
        )
        secret = result["client_secret"]
        assert validate_client_secret(result["client_id"], secret) is True

    def test_validate_client_secret_wrong(self):
        result = register_oauth_client(
            client_name="Conf",
            redirect_uris=["https://example.com"],
            scopes=["read"],
            is_confidential=True,
        )
        assert validate_client_secret(result["client_id"], "wrong_secret") is False


class TestAuthorizationRequest:
    """Test authorization request validation."""

    def _register_public_client(self):
        return register_oauth_client(
            client_name="Test",
            redirect_uris=["https://example.com/cb"],
            scopes=["read"],
            is_confidential=False,
        )

    def _register_confidential_client(self):
        return register_oauth_client(
            client_name="Conf",
            redirect_uris=["https://example.com/cb"],
            scopes=["read"],
            is_confidential=True,
        )

    def test_valid_pkce_request(self):
        client = self._register_public_client()
        params = AuthorizationRequest(
            response_type="code",
            client_id=client["client_id"],
            redirect_uri="https://example.com/cb",
            state="random_state",
            code_challenge=compute_code_challenge(generate_code_verifier(64)),
        )
        error = validate_authorization_request(params)
        assert error is None

    def test_invalid_response_type(self):
        client = self._register_public_client()
        params = AuthorizationRequest(
            response_type="token",  # Invalid
            client_id=client["client_id"],
            redirect_uri="https://example.com/cb",
            state="x",
            code_challenge=compute_code_challenge(generate_code_verifier(64)),
        )
        error = validate_authorization_request(params)
        assert error == "unsupported_response_type"

    def test_invalid_client(self):
        params = AuthorizationRequest(
            response_type="code",
            client_id="nonexistent",
            redirect_uri="https://example.com/cb",
            state="x",
            code_challenge="test",
        )
        error = validate_authorization_request(params)
        assert error == "invalid_client"

    def test_invalid_redirect_uri(self):
        client = self._register_public_client()
        params = AuthorizationRequest(
            response_type="code",
            client_id=client["client_id"],
            redirect_uri="https://evil.com/cb",  # Not registered
            state="x",
            code_challenge=compute_code_challenge(generate_code_verifier(64)),
        )
        error = validate_authorization_request(params)
        assert error == "invalid_redirect_uri"

    def test_pkce_required_for_public_client(self):
        client = self._register_public_client()
        params = AuthorizationRequest(
            response_type="code",
            client_id=client["client_id"],
            redirect_uri="https://example.com/cb",
            state="x",
            code_challenge=None,  # Missing PKCE
        )
        error = validate_authorization_request(params)
        assert error == "code_challenge_required"

    def test_pkce_not_required_for_confidential_client(self):
        client = self._register_confidential_client()
        params = AuthorizationRequest(
            response_type="code",
            client_id=client["client_id"],
            redirect_uri="https://example.com/cb",
            state="x",
        )
        error = validate_authorization_request(params)
        assert error is None


class TestAuthCodeLifecycle:
    """Test authorization code creation and exchange."""

    def _setup(self):
        """Register a client and user, return (client_id, user_id)."""
        _seed_admin()
        client = register_oauth_client(
            client_name="Test",
            redirect_uris=["https://example.com/cb"],
            scopes=["read"],
            is_confidential=False,
        )
        admin = list(_users_db.values())[0]
        return client["client_id"], admin["id"]

    def test_create_authorization_code(self):
        client_id, user_id = self._setup()
        verifier = generate_code_verifier(64)
        challenge = compute_code_challenge(verifier)

        code = create_authorization_code(
            client_id=client_id,
            user_id=user_id,
            redirect_uri="https://example.com/cb",
            scope="read",
            code_challenge=challenge,
        )
        assert len(code) > 20
        assert code in _auth_codes

    def test_exchange_with_pkce_succeeds(self):
        client_id, user_id = self._setup()
        verifier = generate_code_verifier(64)
        challenge = compute_code_challenge(verifier)

        code = create_authorization_code(
            client_id=client_id,
            user_id=user_id,
            redirect_uri="https://example.com/cb",
            scope="read",
            code_challenge=challenge,
        )

        params = TokenExchangeRequest(
            grant_type="authorization_code",
            code=code,
            redirect_uri="https://example.com/cb",
            client_id=client_id,
            code_verifier=verifier,
        )
        tokens = exchange_code_for_tokens(params)
        assert tokens is not None
        assert "access_token" in tokens
        assert "refresh_token" in tokens
        assert tokens["token_type"] == "Bearer"
        assert tokens["scope"] == "read"

    def test_exchange_with_wrong_verifier_fails(self):
        client_id, user_id = self._setup()
        verifier = generate_code_verifier(64)
        challenge = compute_code_challenge(verifier)

        code = create_authorization_code(
            client_id=client_id,
            user_id=user_id,
            redirect_uri="https://example.com/cb",
            scope="read",
            code_challenge=challenge,
        )

        wrong_verifier = generate_code_verifier(64)
        params = TokenExchangeRequest(
            grant_type="authorization_code",
            code=code,
            redirect_uri="https://example.com/cb",
            client_id=client_id,
            code_verifier=wrong_verifier,
        )
        tokens = exchange_code_for_tokens(params)
        assert tokens is None

    def test_code_single_use(self):
        """Authorization code can only be used once."""
        client_id, user_id = self._setup()
        verifier = generate_code_verifier(64)
        challenge = compute_code_challenge(verifier)

        code = create_authorization_code(
            client_id=client_id,
            user_id=user_id,
            redirect_uri="https://example.com/cb",
            scope="read",
            code_challenge=challenge,
        )

        params = TokenExchangeRequest(
            grant_type="authorization_code",
            code=code,
            redirect_uri="https://example.com/cb",
            client_id=client_id,
            code_verifier=verifier,
        )
        # First exchange succeeds
        tokens = exchange_code_for_tokens(params)
        assert tokens is not None

        # Second exchange fails
        params2 = TokenExchangeRequest(
            grant_type="authorization_code",
            code=code,
            redirect_uri="https://example.com/cb",
            client_id=client_id,
            code_verifier=verifier,
        )
        tokens2 = exchange_code_for_tokens(params2)
        assert tokens2 is None

    def test_exchange_with_invalid_code(self):
        client_id, user_id = self._setup()
        params = TokenExchangeRequest(
            grant_type="authorization_code",
            code="invalid_code",
            redirect_uri="https://example.com/cb",
            client_id=client_id,
        )
        tokens = exchange_code_for_tokens(params)
        assert tokens is None

    def test_exchange_wrong_grant_type(self):
        client_id, user_id = self._setup()
        params = TokenExchangeRequest(
            grant_type="refresh_token",
            code="any",
            redirect_uri="https://example.com/cb",
            client_id=client_id,
        )
        tokens = exchange_code_for_tokens(params)
        assert tokens is None

    def test_exchange_wrong_redirect_uri(self):
        client_id, user_id = self._setup()
        verifier = generate_code_verifier(64)
        challenge = compute_code_challenge(verifier)

        code = create_authorization_code(
            client_id=client_id,
            user_id=user_id,
            redirect_uri="https://example.com/cb",
            scope="read",
            code_challenge=challenge,
        )

        params = TokenExchangeRequest(
            grant_type="authorization_code",
            code=code,
            redirect_uri="https://evil.com/cb",  # Wrong redirect
            client_id=client_id,
            code_verifier=verifier,
        )
        tokens = exchange_code_for_tokens(params)
        assert tokens is None


class TestTokenIntrospection:
    """Test token introspection (RFC 7662)."""

    def test_introspect_valid_token(self):
        _seed_admin()
        admin = list(_users_db.values())[0]
        token = create_access_token(admin["id"], admin["email"], admin["role"])
        result = introspect_token(token)
        assert result is not None
        assert result["active"] is True
        assert result["sub"] == admin["id"]
        assert result["email"] == admin["email"]

    def test_introspect_invalid_token(self):
        result = introspect_token("invalid_token_string")
        assert result is None


class TestTokenRevocation:
    """Test token revocation (RFC 7009)."""

    def test_revoke_token(self):
        _seed_admin()
        admin = list(_users_db.values())[0]
        token = create_access_token(admin["id"], admin["email"], admin["role"])
        result = revoke_token(token)
        assert result is True

    def test_is_token_revoked_after_revoke(self):
        _seed_admin()
        admin = list(_users_db.values())[0]
        token = create_access_token(admin["id"], admin["email"], admin["role"])
        revoke_token(token)
        assert is_token_revoked(token) is True

    def test_token_not_revoked_initially(self):
        _seed_admin()
        admin = list(_users_db.values())[0]
        token = create_access_token(admin["id"], admin["email"], admin["role"])
        assert is_token_revoked(token) is False

    def test_revoke_nonexistent_token(self):
        result = revoke_token("garbage")
        assert result is False


class TestPendingConsent:
    """Test consent storage and retrieval."""

    def test_store_and_get_consent(self):
        store_pending_consent(
            state="abc123",
            client_id="client_1",
            redirect_uri="https://example.com/cb",
            scope="read",
            code_challenge="test_challenge",
        )
        consent = get_pending_consent("abc123")
        assert consent is not None
        assert consent["client_id"] == "client_1"
        assert consent["scope"] == "read"

    def test_get_consent_consumes(self):
        """Getting a pending consent should remove it (single use)."""
        store_pending_consent(
            state="abc123",
            client_id="client_1",
            redirect_uri="https://example.com/cb",
            scope="read",
        )
        get_pending_consent("abc123")
        consent = get_pending_consent("abc123")
        assert consent is None

    def test_get_nonexistent_consent(self):
        consent = get_pending_consent("nonexistent")
        assert consent is None


class TestConfidentialClientExchange:
    """Test token exchange with confidential clients (client_secret)."""

    def test_confidential_client_succeeds_with_secret(self):
        client = register_oauth_client(
            client_name="Conf",
            redirect_uris=["https://example.com/cb"],
            scopes=["read"],
            is_confidential=True,
        )
        _seed_admin()
        admin = list(_users_db.values())[0]

        code = create_authorization_code(
            client_id=client["client_id"],
            user_id=admin["id"],
            redirect_uri="https://example.com/cb",
            scope="read",
            # No code_challenge for confidential clients
        )

        params = TokenExchangeRequest(
            grant_type="authorization_code",
            code=code,
            redirect_uri="https://example.com/cb",
            client_id=client["client_id"],
            client_secret=client["client_secret"],
        )
        tokens = exchange_code_for_tokens(params)
        assert tokens is not None
        assert "access_token" in tokens

    def test_confidential_client_fails_without_secret(self):
        client = register_oauth_client(
            client_name="Conf",
            redirect_uris=["https://example.com/cb"],
            scopes=["read"],
            is_confidential=True,
        )
        _seed_admin()
        admin = list(_users_db.values())[0]

        code = create_authorization_code(
            client_id=client["client_id"],
            user_id=admin["id"],
            redirect_uri="https://example.com/cb",
            scope="read",
        )

        params = TokenExchangeRequest(
            grant_type="authorization_code",
            code=code,
            redirect_uri="https://example.com/cb",
            client_id=client["client_id"],
            # No client_secret
        )
        tokens = exchange_code_for_tokens(params)
        assert tokens is None
