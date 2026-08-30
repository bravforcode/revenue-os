"""
OAuth2 API endpoints — Authorization Code with PKCE flow.

Endpoints:
  GET  /oauth/authorize    → Start authorization (redirect to login + consent)
  POST /oauth/authorize    → Submit consent → redirect to client with ?code=
  POST /oauth/token        → Exchange code + code_verifier for tokens
  POST /oauth/introspect   → Introspect an access token (RFC 7662)
  POST /oauth/revoke       → Revoke a token (RFC 7009)
  GET  /oauth/clients      → List registered OAuth clients
  POST /oauth/clients      → Register a new OAuth client
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, EmailStr
from typing import Optional
import urllib.parse

from ..services.oauth2_service import (
    AuthorizationRequest,
    TokenExchangeRequest,
    compute_code_challenge,
    create_authorization_code,
    exchange_code_for_tokens,
    get_pending_consent,
    introspect_token,
    is_token_revoked,
    register_oauth_client,
    revoke_token,
    store_pending_consent,
    validate_authorization_request,
    validate_client,
    # DB-backed async helpers
    db_register_client,
    db_list_clients,
    db_validate_client,
    db_revoke_token,
    db_is_token_revoked,
)
from ..services.auth_service import authenticate_user, _users_db, decode_token
from .deps import get_current_user
from ..db import get_db_session

router = APIRouter(prefix="/oauth", tags=["oauth2"])


# ── Request/Response schemas ───────────────────────────────────────────────

class AuthorizeConsentRequest(BaseModel):
    state: str
    email: EmailStr
    password: str


class TokenRequest(BaseModel):
    grant_type: str = "authorization_code"
    code: str
    redirect_uri: str
    client_id: str
    client_secret: Optional[str] = None
    code_verifier: Optional[str] = None


class IntrospectRequest(BaseModel):
    token: str


class RevokeRequest(BaseModel):
    token: str


class ClientRegistrationRequest(BaseModel):
    client_name: str
    redirect_uris: list[str]
    scopes: list[str] = ["read"]
    is_confidential: bool = False


# ── Authorization endpoint (GET) ──────────────────────────────────────────

@router.get("/authorize")
async def oauth_authorize_get(
    response_type: str = Query(...),
    client_id: str = Query(...),
    redirect_uri: str = Query(...),
    scope: str = Query("read"),
    state: str = Query(...),
    code_challenge: Optional[str] = Query(None),
    code_challenge_method: str = Query("S256"),
):
    """
    Start OAuth2 authorization flow.

    Validates parameters, then returns a consent form (or redirects to login).
    In production, this would render an HTML consent page. Here we return JSON.
    """
    params = AuthorizationRequest(
        response_type=response_type,
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope=scope,
        state=state,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
    )

    error = validate_authorization_request(params)
    if error:
        # RFC 6749 §4.1.2.1 — redirect with error
        separator = "&" if "?" in redirect_uri else "?"
        error_url = f"{redirect_uri}{separator}error={error}&state={state}"
        return RedirectResponse(url=error_url, status_code=302)

    client = validate_client(client_id)
    if not client:
        raise HTTPException(status_code=400, detail="Invalid client_id")

    # Store consent params and return consent form
    store_pending_consent(
        state=state,
        client_id=client_id,
        redirect_uri=redirect_uri,
        scope=scope,
        code_challenge=code_challenge,
        code_challenge_method=code_challenge_method,
    )

    return {
        "message": "Consent required",
        "client_name": client["client_name"],
        "scope": scope,
        "state": state,
        "instructions": "POST to /oauth/authorize with email+password to approve",
    }


# ── Authorization endpoint (POST — consent submission) ────────────────────

@router.post("/authorize")
async def oauth_authorize_post(body: AuthorizeConsentRequest):
    """
    Submit user consent for the authorization request.

    Authenticates the user, creates an authorization code, and redirects
    back to the client with ?code=...&state=...
    """
    consent = get_pending_consent(body.state)
    if not consent:
        raise HTTPException(status_code=400, detail="Invalid or expired consent request")

    # Authenticate user
    user = None
    for u in _users_db.values():
        if u["email"] == body.email:
            if verify_password_fast(body.password, u.get("hashed_password", "")):
                user = u
            break

    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # Create authorization code
    code = create_authorization_code(
        client_id=consent["client_id"],
        user_id=user["id"],
        redirect_uri=consent["redirect_uri"],
        scope=consent["scope"],
        code_challenge=consent.get("code_challenge"),
        code_challenge_method=consent.get("code_challenge_method", "S256"),
    )

    # Redirect back to client with code
    redirect_uri = consent["redirect_uri"]
    separator = "&" if "?" in redirect_uri else "?"
    redirect_url = f"{redirect_uri}{separator}code={code}&state={body.state}"

    return RedirectResponse(url=redirect_url, status_code=302)


# ── Token endpoint ────────────────────────────────────────────────────────

@router.post("/token")
async def oauth_token(body: TokenRequest):
    """
    Exchange authorization code for tokens (RFC 6749 §4.1.3).

    For PKCE clients: must include code_verifier.
    For confidential clients: must include client_secret.
    """
    params = TokenExchangeRequest(
        grant_type=body.grant_type,
        code=body.code,
        redirect_uri=body.redirect_uri,
        client_id=body.client_id,
        client_secret=body.client_secret,
        code_verifier=body.code_verifier,
    )

    tokens = exchange_code_for_tokens(params)
    if not tokens:
        raise HTTPException(
            status_code=400,
            detail="invalid_grant",
            headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
        )

    return Response(
        content=json.dumps(tokens),
        media_type="application/json",
        headers={"Cache-Control": "no-store", "Pragma": "no-cache"},
    )


# ── Token introspection (RFC 7662) ────────────────────────────────────────

@router.post("/introspect")
async def oauth_introspect(body: IntrospectRequest, user=Depends(get_current_user)):
    """
    Introspect an access token — returns token metadata if valid.

    Requires authentication (this is a protected endpoint).
    Checks DB-backed revocation store (survives restarts).
    """
    async with get_db_session() as db:
        if await db_is_token_revoked(db, body.token):
            return {"active": False}

    result = introspect_token(body.token)
    if not result:
        return {"active": False}

    return result


# ── Token revocation (RFC 7009) ───────────────────────────────────────────

@router.post("/revoke")
async def oauth_revoke(body: RevokeRequest, user=Depends(get_current_user)):
    """
    Revoke an access or refresh token.

    Returns 200 even if token was already revoked (idempotent per RFC 7009).
    Persists revocation to DB so it survives server restarts.
    """
    async with get_db_session() as db:
        await db_revoke_token(db, body.token)
    return {"status": "revoked"}


# ── Client management ─────────────────────────────────────────────────────

@router.get("/clients")
async def list_clients(user=Depends(get_current_user)):
    """List all registered OAuth2 clients."""
    async with get_db_session() as db:
        result = await db_list_clients(db)
    return result


@router.post("/clients")
async def register_client(body: ClientRegistrationRequest, user=Depends(get_current_user)):
    """Register a new OAuth2 client application (admin only).

    Persists to DB so client registration survives server restarts.
    """
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")

    async with get_db_session() as db:
        result = await db_register_client(
            db=db,
            client_name=body.client_name,
            redirect_uris=body.redirect_uris,
            scopes=body.scopes,
            is_confidential=body.is_confidential,
        )
    return result


# ── Helper ─────────────────────────────────────────────────────────────────

def verify_password_fast(password: str, hashed: str) -> bool:
    """Fast password verification (reuses auth_service)."""
    import bcrypt
    return bcrypt.checkpw(password.encode("utf-8"), hashed.encode("utf-8"))
