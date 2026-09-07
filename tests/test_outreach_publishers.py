import httpx
import pytest

from revenue_os.services.auto_post.channels.publishers import PublishAdapter, PublishPayload


@pytest.mark.parametrize("media_type", ["image", "video"])
@pytest.mark.parametrize("media_url", [None, ""])
async def test_facebook_missing_media_url_never_publishes_caption(media_type, media_url):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"id": "unintended-text-post"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await PublishAdapter(
            "facebook", {"access_token": "token", "account_id": "account"}, client,
        ).publish(PublishPayload("Approved media caption", media_type=media_type, media_url=media_url))

    assert result.status == "failed"
    assert result.reason == "media_url_required"
    assert requests == []


@pytest.mark.parametrize("channel", sorted(PublishAdapter.SUPPORTED))
async def test_unsupported_media_type_rejected_before_network(channel):
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"id": "unintended-post"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await PublishAdapter(
            channel, {"access_token": "token", "account_id": "account"}, client,
        ).publish(PublishPayload("Caption", media_type="audio", media_url="https://assets.example.test/a.mp3"))

    assert result.status == "failed"
    assert result.reason == "media_type_unsupported"
    assert requests == []
