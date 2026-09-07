"""Portable Auto-Post composition, adapted to asynchronous tenant credentials.

Checkpoint results must be committed before calling publish again. A pending
checkpoint is resumable; an unknown result requires reconciliation by an operator.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

import httpx


@dataclass(frozen=True)
class PublishPayload:
    text: str
    media_type: str = "none"
    media_url: str | None = None
    title: str = ""
    cta_url: str | None = None
    hashtags: tuple[str, ...] = ()
    media_bytes: bytes | None = field(default=None, repr=False)

    def compose(self) -> str:
        return "\n".join(p for p in (self.text.strip(), self.cta_url, " ".join(self.hashtags)) if p)


@dataclass(frozen=True)
class PublishResult:
    status: str
    provider_post_id: str | None = None
    checkpoint: dict = field(default_factory=dict)
    reason: str = ""


class _ProviderFailure(Exception):
    def __init__(self, result: PublishResult):
        self.result = result


class PublishAdapter:
    SUPPORTED = frozenset({"facebook", "instagram", "tiktok", "x", "threads", "linkedin", "pinterest", "youtube"})

    def __init__(self, channel: str, credentials: dict[str, str], client: httpx.AsyncClient):
        if channel not in self.SUPPORTED:
            raise ValueError("unsupported publish channel")
        self.channel, self._credentials, self._client = channel, dict(credentials), client

    async def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        allowed_statuses = kwargs.pop("allowed_statuses", ())
        headers = {"Authorization": f"Bearer {self._credentials['access_token']}", "Cookie": ""}
        headers.update(kwargs.pop("headers", {}))
        response = await self._client.request(method, url, headers=headers, timeout=60, auth=None, follow_redirects=False, **kwargs)
        if response.status_code == 429:
            raise _ProviderFailure(PublishResult("deferred", reason="provider_rate_limit"))
        if response.status_code >= 500:
            raise _ProviderFailure(PublishResult("unknown", reason="provider_uncertain"))
        if not 200 <= response.status_code < 300 and response.status_code not in allowed_statuses:
            raise _ProviderFailure(PublishResult("failed", reason=f"provider_http_{response.status_code}"))
        return response

    @staticmethod
    def _published(value) -> PublishResult:
        if not isinstance(value, str) or not value:
            return PublishResult("unknown", reason="provider_id_missing")
        return PublishResult("published", provider_post_id=value)

    async def publish(self, payload: PublishPayload, *, checkpoint: dict | None = None) -> PublishResult:
        if not self._credentials.get("access_token"):
            return PublishResult("failed", reason="credentials_missing")
        if payload.media_type not in {"none", "image", "video"}:
            return PublishResult("failed", reason="media_type_unsupported")
        if self.channel == "facebook" and payload.media_type in {"image", "video"} and not payload.media_url:
            return PublishResult("failed", reason="media_url_required")
        if payload.media_url:
            parsed = urlsplit(payload.media_url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                return PublishResult("failed", reason="https_media_required")
        if self.channel not in {"x", "youtube"} and not self._credentials.get("account_id"):
            return PublishResult("failed", reason="account_required")
        state = dict(checkpoint or {})
        try:
            return await self._publish(payload, state)
        except _ProviderFailure as exc:
            return PublishResult(exc.result.status, checkpoint=state, reason=exc.result.reason)
        except httpx.HTTPError:
            return PublishResult("unknown", checkpoint=state, reason="transport_uncertain")
        except (ValueError, KeyError, TypeError, IndexError, AttributeError):
            return PublishResult("unknown", checkpoint=state, reason="provider_response_invalid")

    async def _publish(self, payload: PublishPayload, state: dict) -> PublishResult:
        account = quote(self._credentials.get("account_id", ""), safe="")
        text = payload.compose()
        if self.channel == "facebook":
            path, body = "feed", {"message": text}
            if payload.media_type == "image" and payload.media_url:
                path, body = "photos", {"caption": text, "url": payload.media_url}
            elif payload.media_type == "video" and payload.media_url:
                path, body = "videos", {"description": text, "file_url": payload.media_url}
            response = await self._request("POST", f"https://graph.facebook.com/v23.0/{account}/{path}", json=body)
            data = response.json()
            return self._published(data.get("post_id") or data.get("id"))
        if self.channel == "x":
            if payload.media_type != "none":
                return PublishResult("failed", reason="text_only_adapter")
            response = await self._request("POST", "https://api.x.com/2/tweets", json={"text": text})
            return self._published(response.json()["data"]["id"])
        if self.channel == "linkedin":
            if payload.media_type != "none":
                return PublishResult("failed", reason="text_only_adapter")
            author = self._credentials["account_id"]
            if not author.startswith("urn:li:"):
                author = f"urn:li:person:{author}"
            response = await self._request("POST", "https://api.linkedin.com/rest/posts", json={
                "author": author, "commentary": text, "visibility": "PUBLIC",
                "distribution": {"feedDistribution": "MAIN_FEED", "targetEntities": [], "thirdPartyDistributionChannels": []},
                "lifecycleState": "PUBLISHED", "isReshareDisabledByAuthor": False,
            }, headers={"LinkedIn-Version": "202604", "X-Restli-Protocol-Version": "2.0.0"})
            return self._published(response.headers.get("x-restli-id"))
        if self.channel == "pinterest":
            if payload.media_type != "image" or not payload.media_url:
                return PublishResult("failed", reason="image_required")
            body = {"board_id": self._credentials["account_id"], "title": (payload.title or text)[:100],
                    "description": text[:500], "media_source": {"source_type": "image_url", "url": payload.media_url}}
            if payload.cta_url:
                body["link"] = payload.cta_url
            response = await self._request("POST", "https://api.pinterest.com/v5/pins", json=body)
            return self._published(response.json().get("id"))
        if self.channel in {"instagram", "threads"}:
            return await self._container(payload, state, account)
        if self.channel == "tiktok":
            return await self._tiktok(payload, state)
        return await self._youtube(payload, state)

    async def _container(self, payload: PublishPayload, state: dict, account: str) -> PublishResult:
        instagram = self.channel == "instagram"
        if instagram and (payload.media_type not in {"image", "video"} or not payload.media_url):
            return PublishResult("failed", reason="image_or_video_required")
        # Both Instagram transports use Instagram Login business credentials.
        host = "https://graph.instagram.com/v23.0" if instagram else "https://graph.threads.net/v1.0"
        create_path, publish_path = ("media", "media_publish") if instagram else ("threads", "threads_publish")
        if not state.get("container_id"):
            body = {"caption" if instagram else "text": payload.compose()}
            if not instagram:
                body["media_type"] = "TEXT" if payload.media_type == "none" else payload.media_type.upper()
            if payload.media_type == "image":
                body["image_url"] = payload.media_url
            if payload.media_type == "video":
                body.update(media_type="REELS" if instagram else "VIDEO", video_url=payload.media_url)
            response = await self._request("POST", f"{host}/{account}/{create_path}", json=body)
            container = response.json().get("id")
            if not container:
                return PublishResult("unknown", reason="container_missing")
            return PublishResult("pending", checkpoint={"container_id": container})
        container = quote(state["container_id"], safe="")
        response = await self._request("GET", f"{host}/{container}", params={"fields": "status_code" if instagram else "status"})
        status = response.json().get("status_code" if instagram else "status")
        if status in {"ERROR", "EXPIRED"}:
            return PublishResult("failed", checkpoint=state, reason="container_failed")
        if status != "FINISHED":
            return PublishResult("pending", checkpoint=state)
        response = await self._request("POST", f"{host}/{account}/{publish_path}", json={"creation_id": state["container_id"]})
        return self._published(response.json().get("id"))

    async def _tiktok(self, payload: PublishPayload, state: dict) -> PublishResult:
        host = "https://open.tiktokapis.com/v2/post/publish"
        if payload.media_type != "video" or not payload.media_url:
            return PublishResult("failed", reason="video_url_required")
        if not state.get("publish_id"):
            response = await self._request("POST", f"{host}/video/init/", json={
                "post_info": {"title": (payload.title or payload.text)[:150], "privacy_level": "SELF_ONLY"},
                "source_info": {"source": "PULL_FROM_URL", "video_url": payload.media_url},
            })
            data = response.json()
            if data.get("error", {}).get("code", "ok") != "ok":
                return PublishResult("failed", reason="provider_rejected")
            publish_id = data["data"].get("publish_id")
            if not publish_id:
                return PublishResult("unknown", reason="publish_id_missing")
            return PublishResult("pending", checkpoint={"publish_id": publish_id})
        response = await self._request("POST", f"{host}/status/fetch/", json={"publish_id": state["publish_id"]})
        data = response.json()["data"]
        if data.get("status") == "PUBLISH_COMPLETE":
            ids = data.get("publicaly_available_post_id") or []
            if ids and isinstance(ids[0], (int, str)):
                return PublishResult("published", provider_post_id=str(ids[0]), checkpoint=state)
            return PublishResult("published", checkpoint=state, reason="private_publish_complete")
        if data.get("status") in {"FAILED", "PUBLISH_FAILED"}:
            return PublishResult("failed", checkpoint=state, reason="publish_failed")
        return PublishResult("pending", checkpoint=state)

    async def _youtube(self, payload: PublishPayload, state: dict) -> PublishResult:
        if payload.media_type != "video" or not payload.media_bytes:
            return PublishResult("failed", reason="video_bytes_required")
        if not state.get("upload_url"):
            response = await self._request("POST", "https://www.googleapis.com/upload/youtube/v3/videos",
                params={"uploadType": "resumable", "part": "snippet,status"},
                json={"snippet": {"title": (payload.title or payload.text)[:100], "description": payload.compose()},
                      "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False}},
                headers={"X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(payload.media_bytes))})
            location = response.headers.get("Location", "")
            if not self._upload_url_allowed(location):
                return PublishResult("unknown", reason="upload_location_invalid")
            return PublishResult("pending", checkpoint={"upload_url": location})
        if not self._upload_url_allowed(state["upload_url"]):
            return PublishResult("failed", reason="upload_location_invalid")
        size = len(payload.media_bytes)
        response = await self._request("PUT", state["upload_url"], content=b"", allowed_statuses=(308,),
                                       headers={"Content-Range": f"bytes */{size}", "Content-Length": "0"})
        if response.status_code in {200, 201}:
            return self._published(response.json().get("id"))
        received = response.headers.get("Range", "")
        if received and not received.startswith("bytes=0-"):
            return PublishResult("unknown", checkpoint=state, reason="upload_range_invalid")
        offset = int(received.split("-")[-1]) + 1 if received else 0
        if not 0 <= offset < size:
            return PublishResult("unknown", checkpoint=state, reason="upload_range_invalid")
        response = await self._request("PUT", state["upload_url"], content=payload.media_bytes[offset:],
            allowed_statuses=(308,), headers={"Content-Type": "video/mp4",
                                             "Content-Range": f"bytes {offset}-{size-1}/{size}"})
        if response.status_code == 308:
            return PublishResult("pending", checkpoint=state)
        return self._published(response.json().get("id"))

    @staticmethod
    def _upload_url_allowed(url: str) -> bool:
        parsed = urlsplit(url)
        return (parsed.scheme == "https" and parsed.hostname == "www.googleapis.com"
                and not parsed.username and not parsed.password and parsed.port in {None, 443})
