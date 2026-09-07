"""Sessionless public structured-data discovery, gated by source policy and robots."""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx

SOURCE_HOSTS = {
    "shopee": frozenset({"shopee.co.th", "shopee.co.id", "shopee.vn", "shopee.com.my", "shopee.ph", "shopee.sg"}),
    "lazada": frozenset({"www.lazada.co.th", "www.lazada.co.id", "www.lazada.vn", "www.lazada.com.my", "www.lazada.com.ph", "www.lazada.sg"}),
    "facebook": frozenset({"www.facebook.com"}),
    "instagram": frozenset({"www.instagram.com"}),
}
USER_AGENT = "RevenueOSDiscovery/2.0"


@dataclass(frozen=True)
class DiscoveryPolicy:
    enabled: bool = False
    allowed_hosts: frozenset[str] = frozenset()
    policy_ref: str = ""


class DiscoveryBlocked(ValueError):
    """The source cannot be fetched under its current policy."""


class _StructuredData(HTMLParser):
    def __init__(self):
        super().__init__()
        self.active = False
        self.parts = []
        self.documents = []

    def handle_starttag(self, tag, attrs):
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self.active, self.parts = True, []

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.active:
            try:
                self.documents.append(json.loads("".join(self.parts)))
            except (ValueError, RecursionError):
                pass
            self.active = False


class PublicDiscovery:
    def __init__(self, client: httpx.AsyncClient):
        self.client = client

    async def _fetch(self, url: str) -> str:
        try:
            request = httpx.Request("GET", url, headers={"User-Agent": USER_AGENT},
                                    extensions={"timeout": {"connect": 15, "read": 15, "write": 15, "pool": 15}})
            response = await self.client.send(request, auth=None, follow_redirects=False, stream=True)
            try:
                if response.status_code != 200:
                    raise DiscoveryBlocked(f"source_http_{response.status_code}")
                chunks, length = [], 0
                async for chunk in response.aiter_bytes():
                    length += len(chunk)
                    if length > 2_000_000:
                        raise DiscoveryBlocked("source_too_large")
                    chunks.append(chunk)
                return b"".join(chunks).decode("utf-8", errors="replace")
            finally:
                await response.aclose()
        except httpx.HTTPError:
            raise DiscoveryBlocked("source_unavailable") from None

    async def discover(self, source: str, url: str, policy: DiscoveryPolicy) -> list[dict]:
        if not policy.enabled:
            raise DiscoveryBlocked("source_disabled")
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname not in SOURCE_HOSTS.get(source, ())
                or parsed.hostname not in policy.allowed_hosts or parsed.username or parsed.password
                or parsed.port not in {None, 443}):
            raise DiscoveryBlocked("source_host_not_allowed")
        if not policy.policy_ref.strip():
            raise DiscoveryBlocked("source_policy_required")
        robots_url = f"https://{parsed.hostname}/robots.txt"
        robots = RobotFileParser()
        robots.parse((await self._fetch(robots_url)).splitlines())
        if not robots.can_fetch(USER_AGENT, url):
            raise DiscoveryBlocked("robots_denied")
        page = await self._fetch(url)
        if any(marker in page.lower() for marker in (
            "captcha", "checkpoint_required", "login_required", "verify you are human", "access denied",
        )):
            raise DiscoveryBlocked("source_challenge")
        parser = _StructuredData()
        parser.feed(page)
        candidates = list(parser.documents)
        profiles, seen = [], set()
        while candidates and len(profiles) < 100:
            value = candidates.pop()
            if isinstance(value, list):
                candidates.extend(value[:1000])
                continue
            if not isinstance(value, dict):
                continue
            if isinstance(value.get("@graph"), list):
                candidates.extend(value["@graph"][:1000])
            kinds = value.get("@type", [])
            kinds = [kinds] if isinstance(kinds, str) else kinds
            if not isinstance(kinds, list) or not {kind for kind in kinds if isinstance(kind, str)} & {"Store", "Organization", "LocalBusiness"}:
                continue
            name = value.get("name")
            if not isinstance(name, str) or not name.strip():
                continue
            identity = hashlib.sha256(json.dumps([source, url, name], ensure_ascii=False).encode()).hexdigest()
            if identity in seen:
                continue
            seen.add(identity)
            email = value.get("email")
            profiles.append({"name": name[:255], "email": email if isinstance(email, str) else None,
                "source": source, "source_url": url, "source_id": identity,
                "observed_at": datetime.now(UTC).isoformat(), "policy_ref": policy.policy_ref,
                "consent": False})
        return profiles
