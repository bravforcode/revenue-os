"""
API Key & OAuth2 management endpoints.
"""
from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel

from ..services.apikey_service import (
    create_api_key, validate_api_key, list_api_keys, revoke_api_key,
    rotate_api_key, SCOPES,
    create_oauth_client, validate_oauth_client, issue_oauth_token,
    revoke_oauth_token, list_oauth_clients,
)
from .deps import get_current_user, require_role

router = APIRouter(prefix="/api/keys", tags=["api-keys"])


# ── API Key endpoints ───────────────────────────────────────────────────────

class ApiKeyCreate(BaseModel):
    name: str
    scopes: list[str]
    rate_limit: int = 1000
    expires_in_days: Optional[int] = None


@router.get("/scopes")
async def list_scopes(current_user: dict = Depends(get_current_user)):
    """List all available API key scopes."""
    return {"scopes": [{"key": k, "description": v} for k, v in SCOPES.items()]}


@router.get("")
async def list_keys(
    current_user: dict = Depends(require_role("admin")),
):
    """List all API keys (admin only)."""
    keys = list_api_keys()
    return {"keys": keys, "count": len(keys)}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_key(
    body: ApiKeyCreate,
    current_user: dict = Depends(require_role("admin")),
):
    """Create a new API key (admin only). Key is shown once."""
    try:
        result = create_api_key(
            name=body.name, scopes=body.scopes,
            owner_email=current_user["email"],
            rate_limit=body.rate_limit,
            expires_in_days=body.expires_in_days,
        )
        return {"status": "created", "key": result}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/{key_id}/revoke")
async def revoke_key(
    key_id: str,
    current_user: dict = Depends(require_role("admin")),
):
    """Revoke an API key."""
    ok = revoke_api_key(key_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Key not found")
    return {"status": "revoked"}


@router.post("/{key_id}/rotate")
async def rotate_key(
    key_id: str,
    current_user: dict = Depends(require_role("admin")),
):
    """Rotate an API key — creates new, deactivates old."""
    result = rotate_api_key(key_id)
    if not result:
        raise HTTPException(status_code=404, detail="Key not found")
    return {"status": "rotated", "key": result}


# ── OAuth2 Client endpoints ─────────────────────────────────────────────────

class OAuthClientCreate(BaseModel):
    client_name: str
    redirect_uris: list[str] = []
    scopes: list[str]
    grant_types: list[str] = ["client_credentials"]


class OAuthTokenRequest(BaseModel):
    grant_type: str = "client_credentials"
    client_id: str
    client_secret: str
    scope: str = ""


@router.get("/oauth/clients")
async def list_clients(
    current_user: dict = Depends(require_role("admin")),
):
    """List registered OAuth2 clients."""
    clients = list_oauth_clients()
    return {"clients": clients, "count": len(clients)}


@router.post("/oauth/clients", status_code=status.HTTP_201_CREATED)
async def register_client(
    body: OAuthClientCreate,
    current_user: dict = Depends(require_role("admin")),
):
    """Register a new OAuth2 client (admin only)."""
    result = create_oauth_client(
        client_name=body.client_name,
        redirect_uris=body.redirect_uris,
        scopes=body.scopes,
        grant_types=body.grant_types,
    )
    return {"status": "created", "client": result}


@router.post("/oauth/token")
async def get_oauth_token(body: OAuthTokenRequest):
    """Issue OAuth2 access token (client_credentials grant)."""
    if body.grant_type != "client_credentials":
        raise HTTPException(status_code=400, detail="Unsupported grant type")

    client = validate_oauth_client(body.client_id, body.client_secret)
    if not client:
        raise HTTPException(status_code=401, detail="Invalid client credentials")

    try:
        token = issue_oauth_token(body.client_id, body.scope)
        return token
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/oauth/revoke")
async def revoke_token(
    token: str,
    current_user: dict = Depends(require_role("admin")),
):
    """Revoke an OAuth2 token."""
    ok = revoke_oauth_token(token)
    if not ok:
        raise HTTPException(status_code=404, detail="Token not found")
    return {"status": "revoked"}
