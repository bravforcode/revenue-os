import httpx
import pytest

from revenue_os.services.auto_post.channels.publishers import PublishAdapter, PublishPayload


@pytest.mark.parametrize("channel,path,payload,reply", [
    ("facebook", "/v23.0/account/feed", PublishPayload("Hello"), {"id": "post-1"}),
    ("x", "/2/tweets", PublishPayload("Hello"), {"data": {"id": "post-1"}}),
    ("linkedin", "/rest/posts", PublishPayload("Hello"), {"id": "post-1"}),
    ("pinterest", "/v5/pins", PublishPayload("Hello", media_type="image", media_url="https://assets.example.test/photo.jpg"), {"id": "post-1"}),
])
async def test_single_step_publish_contract(channel, path, payload, reply):
    def handler(request):
        assert request.url.path == path
        assert request.headers["Authorization"] == "Bearer token"
        return httpx.Response(201, json=reply, headers={"x-restli-id": "post-1"})
    async with httpx.AsyncClient(auth=("shared", "wrong"), transport=httpx.MockTransport(handler)) as client:
        result = await PublishAdapter(channel, {"access_token": "token", "account_id": "account"}, client).publish(payload)
    assert result.status == "published" and result.provider_post_id == "post-1"


@pytest.mark.parametrize("channel", ["instagram", "threads"])
async def test_container_checkpoint_is_returned_before_publish(channel):
    requests = []
    def handler(request):
        requests.append(request)
        assert request.url.host == ("graph.instagram.com" if channel == "instagram" else "graph.threads.net")
        if request.method == "GET":
            return httpx.Response(200, json={"status_code": "FINISHED", "status": "FINISHED"})
        return httpx.Response(200, json={"id": "container-1" if len(requests) == 1 else "post-1"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = PublishAdapter(channel, {"access_token": "token", "account_id": "account"}, client)
        payload = PublishPayload("hello", media_type="image", media_url="https://assets.example.test/photo.jpg")
        first = await adapter.publish(payload)
        assert first.status == "pending" and len(requests) == 1
        assert first.checkpoint["container_id"] == "container-1"
        second = await adapter.publish(payload, checkpoint=first.checkpoint)
        assert second.status == "published" and second.provider_post_id == "post-1"
        assert len(requests) == 3


async def test_tiktok_polls_existing_publish_id_without_reinitializing():
    seen = []
    def handler(request):
        seen.append(request.url.path)
        if request.url.path.endswith("init/"):
            return httpx.Response(200, json={"data": {"publish_id": "job-1"}, "error": {"code": "ok"}})
        return httpx.Response(200, json={"data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": ["post-1"]}, "error": {"code": "ok"}})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = PublishAdapter("tiktok", {"access_token": "token", "account_id": "account"}, client)
        payload = PublishPayload("hello", media_type="video", media_url="https://assets.example.test/movie.mp4")
        first = await adapter.publish(payload)
        assert first.status == "pending"
        second = await adapter.publish(payload, checkpoint=first.checkpoint)
    assert second.status == "published"
    assert len(seen) == 2 and seen[1].endswith("status/fetch/")


async def test_youtube_persists_upload_session_before_bytes():
    seen = []
    def handler(request):
        seen.append(request)
        if request.method == "POST":
            return httpx.Response(200, headers={"Location": "https://www.googleapis.com/upload/session-1"})
        if not request.content:
            assert request.headers["Content-Range"] == "bytes */11"
            return httpx.Response(308)
        assert request.content == b"video bytes"
        return httpx.Response(200, json={"id": "video-1"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = PublishAdapter("youtube", {"access_token": "token"}, client)
        payload = PublishPayload("hello", media_type="video", media_bytes=b"video bytes")
        first = await adapter.publish(payload)
        assert first.status == "pending" and len(seen) == 1
        second = await adapter.publish(payload, checkpoint=first.checkpoint)
    assert second.status == "published" and second.provider_post_id == "video-1"


async def test_publish_timeout_is_unknown_not_retried():
    def handler(request):
        raise httpx.ReadTimeout("sensitive", request=request)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await PublishAdapter("facebook", {"access_token": "token", "account_id": "account"}, client).publish(PublishPayload("hi"))
    assert result.status == "unknown" and "sensitive" not in result.reason


async def test_youtube_rejects_untrusted_upload_location():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(
        200, headers={"Location": "https://attacker.example/upload"}))) as client:
        result = await PublishAdapter("youtube", {"access_token": "token"}, client).publish(
            PublishPayload("hi", media_type="video", media_bytes=b"video"))
    assert result.status == "unknown"


@pytest.mark.parametrize("ids,expected", [([12345], "12345"), ([], None)])
async def test_tiktok_completed_ids_are_not_job_ids(ids, expected):
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json={
        "data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": ids}}))) as client:
        result = await PublishAdapter("tiktok", {"access_token": "token", "account_id": "a"}, client).publish(
            PublishPayload("hi", media_type="video", media_url="https://assets.example.test/v.mp4"), checkpoint={"publish_id": "job-1"})
    assert result.status == "published" and result.provider_post_id == expected


async def test_youtube_resumes_after_acknowledged_bytes():
    def handler(request):
        if not request.content:
            return httpx.Response(308, headers={"Range": "bytes=0-4"})
        assert request.content == b" bytes"
        assert request.headers["Content-Range"] == "bytes 5-10/11"
        return httpx.Response(200, json={"id": "video-1"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await PublishAdapter("youtube", {"access_token": "token"}, client).publish(
            PublishPayload("hi", media_type="video", media_bytes=b"video bytes"),
            checkpoint={"upload_url": "https://www.googleapis.com/upload/session-1"})
    assert result.status == "published"


async def test_publish_nonobject_json_is_unknown():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, json=[]))) as client:
        result = await PublishAdapter("facebook", {"access_token": "token", "account_id": "a"}, client).publish(PublishPayload("hi"))
    assert result.status == "unknown"
