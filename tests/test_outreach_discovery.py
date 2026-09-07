import httpx
import pytest

from revenue_os.services.auto_post.discovery import (
    DiscoveryBlocked,
    DiscoveryPolicy,
    PublicDiscovery,
)


async def test_disabled_discovery_does_not_access_network():
    with pytest.raises(DiscoveryBlocked, match="disabled"):
        await PublicDiscovery(None).discover("shopee", "https://shopee.co.th/shop/1", DiscoveryPolicy())


async def test_robots_denial_prevents_page_fetch():
    seen = []
    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(200, text="User-agent: *\nDisallow: /")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(DiscoveryBlocked, match="robots"):
            await PublicDiscovery(client).discover("shopee", "https://shopee.co.th/shop/1",
                DiscoveryPolicy(True, frozenset({"shopee.co.th"}), "review-1"))
    assert len(seen) == 1


@pytest.mark.parametrize("source,host", [("shopee", "shopee.co.th"), ("lazada", "www.lazada.co.th"),
                                         ("facebook", "www.facebook.com"), ("instagram", "www.instagram.com")])
async def test_public_structured_business_data_retains_provenance(source, host):
    def handler(request):
        assert not request.headers.get("cookie")
        assert "authorization" not in request.headers
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(200, text='<script type="application/ld+json">{"@type":"Store","name":"Merchant","url":"https://'+host+'/shop/1","email":"hello@example.test"}</script>')
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        profiles = await PublicDiscovery(client).discover(source, "https://"+host+"/shop/1",
            DiscoveryPolicy(True, frozenset({host}), "review-1"))
    assert profiles[0]["name"] == "Merchant"
    assert profiles[0]["source"] == source and profiles[0]["consent"] is False
    assert profiles[0]["source_url"].startswith("https://"+host)
    assert profiles[0]["policy_ref"] == "review-1"


async def test_challenge_and_unsupported_host_fail_closed():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(
        200, text="User-agent: *\nAllow: /" if request.url.path == "/robots.txt" else "Please complete the CAPTCHA"))) as client:
        crawler = PublicDiscovery(client)
        policy = DiscoveryPolicy(True, frozenset({"shopee.co.th", "127.0.0.1"}), "review-1")
        with pytest.raises(DiscoveryBlocked, match="host"):
            await crawler.discover("shopee", "https://127.0.0.1/private", policy)
        with pytest.raises(DiscoveryBlocked, match="challenge"):
            await crawler.discover("shopee", "https://shopee.co.th/shop/1", policy)


async def test_shared_client_auth_and_cookies_are_never_sent():
    def handler(request):
        assert "authorization" not in request.headers
        assert not request.headers.get("cookie")
        return httpx.Response(200, text="User-agent: *\nAllow: /")
    async with httpx.AsyncClient(headers={"Authorization": "Bearer secret"}, cookies={"session": "secret"},
                                 auth=("user", "secret"), transport=httpx.MockTransport(handler)) as client:
        assert await PublicDiscovery(client).discover("shopee", "https://shopee.co.th/shop/1",
            DiscoveryPolicy(True, frozenset({"shopee.co.th"}), "review-1")) == []
