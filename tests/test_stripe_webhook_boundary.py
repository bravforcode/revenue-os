import hashlib
import hmac
import json
import time

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from revenue_os.api.webhooks import stripe_webhook


def request(payload):
    async def receive():
        return {"type": "http.request", "body": payload, "more_body": False}
    return Request({"type": "http", "method": "POST", "path": "/stripe", "headers": []}, receive)


async def test_canonical_webhook_rejects_placeholder_even_with_header(monkeypatch):
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", "whsec_xxx")
    with pytest.raises(HTTPException) as exc:
        await stripe_webhook(request(b'{"type":"unhandled"}'), "fake", None)
    assert exc.value.status_code in {400, 503}


async def test_canonical_webhook_accepts_valid_signature_without_api_key(monkeypatch):
    secret = "whsec_test_" + "s"*32
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    payload = json.dumps({"id": "evt-test", "type": "unhandled", "data": {"object": {}}}).encode()
    timestamp = int(time.time())
    digest = hmac.new(secret.encode(), str(timestamp).encode()+b"."+payload, hashlib.sha256).hexdigest()
    result = await stripe_webhook(request(payload), f"t={timestamp},v1={digest}", None)
    assert result["status"] == "processed"
