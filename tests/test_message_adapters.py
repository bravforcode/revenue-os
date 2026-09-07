import json
from uuid import uuid4

import httpx
import pytest

from revenue_os.services.auto_post.channels.messages import MessageAdapter, MessagePayload


@pytest.mark.parametrize("channel,path,response", [
    ("email", "/emails", {"id": "provider-1"}),
    ("line", "/v2/bot/message/push", {"sentMessages": [{"id": "provider-1"}]}),
    ("messenger", "/v23.0/account/messages", {"message_id": "provider-1"}),
    ("instagram", "/v23.0/account/messages", {"message_id": "provider-1"}),
    ("whatsapp", "/v23.0/account/messages", {"messages": [{"id": "provider-1"}]}),
    ("x", "/2/dm_conversations/with/recipient/messages", {"data": {"dm_event_id": "provider-1"}}),
])
async def test_provider_contract(channel, path, response):
    seen = []
    def handler(request):
        seen.append(request)
        assert request.url.path == path
        assert request.headers["Authorization"] == "Bearer private-token"
        assert "private-token" not in str(request.url)
        return httpx.Response(200, json=response)
    async with httpx.AsyncClient(auth=("shared", "wrong"), transport=httpx.MockTransport(handler)) as client:
        adapter = MessageAdapter(channel, {"access_token": "private-token", "account_id": "account",
                                           "from_email": "sender@example.test"}, client)
        key = str(uuid4())
        result = await adapter.send(MessagePayload("recipient", "Hello", subject="Hi"), idempotency_key=key)
        assert result.status == "sent"
        assert result.provider_message_id == "provider-1"
        assert len(seen) == 1
        if channel == "email":
            assert seen[0].headers["Idempotency-Key"] == key
        if channel == "line":
            assert seen[0].headers["X-Line-Retry-Key"] == key


async def test_whatsapp_template_request():
    def handler(request):
        body = json.loads(request.content)
        assert body["type"] == "template"
        assert body["template"] == {"name": "welcome", "language": {"code": "en"}}
        return httpx.Response(200, json={"messages": [{"id": "wa-1"}]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await MessageAdapter("whatsapp", {"access_token": "token", "account_id": "account"}, client).send(
            MessagePayload("recipient", "", template_name="welcome"), idempotency_key=str(uuid4()))
    assert result.status == "sent"


@pytest.mark.parametrize("status,expected", [(401, "failed"), (429, "deferred"), (500, "unknown")])
async def test_provider_errors_never_leak_response_or_retry_blindly(status, expected):
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(status, text="secret-provider-payload")
    )) as client:
        result = await MessageAdapter("email", {"access_token": "private-token", "from_email": "a@b.test"}, client).send(
            MessagePayload("r@b.test", "hello"), idempotency_key=str(uuid4()))
    assert result.status == expected
    assert "secret" not in result.reason


async def test_timeout_is_unknown_and_not_retried():
    calls = 0
    def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("secret", request=request)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await MessageAdapter("x", {"access_token": "token"}, client).send(
            MessagePayload("recipient", "hello"), idempotency_key=str(uuid4()))
    assert result.status == "unknown" and calls == 1


async def test_no_credentials_fails_before_network():
    result = await MessageAdapter("email", {}, None).send(MessagePayload("x", "hello"), idempotency_key=str(uuid4()))
    assert result.status == "failed" and result.reason == "credentials_missing"


@pytest.mark.parametrize("body", [[], None, {"data": []}])
async def test_malformed_success_is_unknown(body):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(
        200, content=json.dumps(body), headers={"content-type": "application/json"}))) as client:
        result = await MessageAdapter("email", {"access_token": "token", "from_email": "a@b.test"}, client).send(
            MessagePayload("r@b.test", "hi"), idempotency_key=str(uuid4()))
    assert result.status == "unknown"
