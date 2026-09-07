from types import SimpleNamespace

import pytest

from revenue_os.services.auto_post.crypto import EnvelopeCipher
from revenue_os.services.auto_post.drafts import generate_draft


class Cache:
    def __init__(self):
        self.data = {}
    async def get(self, key):
        return self.data.get(key)
    async def set(self, key, value, **kwargs):
        self.data[key] = value
    async def eval(self, *args):
        return 1


class Client:
    def __init__(self):
        self.calls = 0
        self.messages = self
    async def create(self, **kwargs):
        self.calls += 1
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="Hello from our team.")],
                               usage=SimpleNamespace(input_tokens=20, output_tokens=10))


FIELDS = dict(language="en", step=0, sender="Team", offer="inventory planning", name="Mali", company="Studio")


async def test_drafts_disabled_by_default_make_no_provider_call():
    client = Client()
    result = await generate_draft("tenant-a", FIELDS, client=client)
    assert result.source == "template" and client.calls == 0


async def test_ai_cache_is_encrypted_and_tenant_bound(monkeypatch):
    monkeypatch.setenv("OUTREACH_AI_ENABLED", "true")
    monkeypatch.setenv("OUTREACH_AI_MODEL", "configured-model")
    client, cache, cipher = Client(), Cache(), EnvelopeCipher(lambda: b"a"*32)
    first = await generate_draft("tenant-a", FIELDS, requested=True, client=client, cache=cache, cipher=cipher)
    second = await generate_draft("tenant-a", FIELDS, requested=True, client=client, cache=cache, cipher=cipher)
    assert first.source == "ai" and second.source == "cache" and client.calls == 1
    assert "Reply STOP" in first.draft.body
    assert not any(b"Hello" in value for value in cache.data.values())
    await generate_draft("tenant-b", FIELDS, requested=True, client=client, cache=cache, cipher=cipher)
    assert client.calls == 2


@pytest.mark.parametrize("failure", ["budget", "cache", "provider"])
async def test_ai_failures_fall_back_without_false_usage(monkeypatch, failure):
    monkeypatch.setenv("OUTREACH_AI_ENABLED", "true")
    monkeypatch.setenv("OUTREACH_AI_MODEL", "configured-model")
    cache, client = Cache(), Client()
    async def denied(*args):
        if failure == "budget":
            return 0
        raise RuntimeError("unavailable")
    if failure in {"budget", "cache"}:
        cache.eval = denied
    else:
        client.create = denied
    result = await generate_draft("tenant-a", FIELDS, requested=True, cache=cache, client=client,
                                  cipher=EnvelopeCipher(lambda: b"a"*32))
    assert result.source == "template" and result.input_tokens is None


async def test_cache_write_failure_preserves_actual_provider_usage(monkeypatch):
    monkeypatch.setenv("OUTREACH_AI_ENABLED", "true")
    monkeypatch.setenv("OUTREACH_AI_MODEL", "configured-model")
    cache = Cache()
    async def unavailable(*args, **kwargs):
        raise RuntimeError("cache unavailable")
    cache.set = unavailable
    result = await generate_draft("tenant-a", FIELDS, requested=True, cache=cache, client=Client(),
                                  cipher=EnvelopeCipher(lambda: b"a"*32))
    assert result.input_tokens == 20 and result.output_tokens == 10
    assert result.source == "ai"
