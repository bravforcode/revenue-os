"""Authenticated membership boundaries for the dedicated outreach router."""
from datetime import UTC, datetime

import httpx
from fastapi import FastAPI

from . import test_outreach_service as service_tests

migration_database = service_tests.migration_database
outreach_sessions = service_tests.outreach_sessions
cipher = service_tests.cipher


async def test_api_requires_membership_and_ignores_tenant_header(outreach_sessions):
    from revenue_os.api.auto_post import deps
    from revenue_os.api.auto_post.router import router
    from revenue_os.api.deps import get_current_user
    from revenue_os.models import Lead, TenantMembership

    app = FastAPI()
    app.include_router(router)
    user = {"id": "manager-1", "role": "manager", "is_active": True}
    app.dependency_overrides[get_current_user] = lambda: user
    async def database():
        async with outreach_sessions() as db:
            yield db
            await db.commit()
    app.dependency_overrides[deps.db_session] = database
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        assert (await client.get("/api/auto-post/leads")).status_code == 403
        async with outreach_sessions() as db:
            db.add(TenantMembership(tenant_id="one", user_id=user["id"], role="tenant_owner",
                created_at=datetime.now(UTC), updated_at=datetime.now(UTC)))
            other = Lead(tenant_id="two", email="other@example.test")
            db.add(other)
            await db.commit()
            other_id = str(other.id)
        response = await client.post("/api/auto-post/leads", json={"email": "new@example.com"},
                                     headers={"X-Tenant-ID": "two"})
        assert response.status_code == 201, response.text
        assert response.json()["tenant_id"] == "one"
        assert (await client.get(f"/api/auto-post/leads/{other_id}/messages")).status_code == 404
        assert (await client.post("/api/auto-post/leads", json={"tenant_id": "two"})).status_code == 422
        user["role"] = "viewer"
        assert (await client.post("/api/auto-post/leads", json={})).status_code == 403


async def test_template_publication_discovery_and_rotation_workflows(outreach_sessions, cipher, monkeypatch):
    from revenue_os.api.auto_post import deps
    from revenue_os.api.auto_post import router as routes
    from revenue_os.api.deps import get_current_user
    from revenue_os.models import TenantMembership
    from revenue_os.services.auto_post.service import OutreachService

    monkeypatch.delenv("OUTREACH_DISCOVERY_ENABLED", raising=False)
    monkeypatch.setattr(routes, "OutreachService", lambda db, tenant_id, actor:
        OutreachService(db, tenant_id, cipher=cipher, actor=actor))
    app = FastAPI()
    app.include_router(routes.router)
    user = {"id": "admin-1", "role": "admin", "is_active": True}
    app.dependency_overrides[get_current_user] = lambda: user
    async def database():
        async with outreach_sessions() as db:
            yield db
            await db.commit()
    app.dependency_overrides[deps.db_session] = database
    async with outreach_sessions() as db:
        db.add(TenantMembership(tenant_id="one", user_id=user["id"], role="tenant_owner",
            created_at=datetime.now(UTC), updated_at=datetime.now(UTC)))
        service = OutreachService(db, "one", cipher=cipher)
        lead, contact, connection, _ = await service_tests.seeded(service)
        campaign = await service.create_campaign(name="Sequence", sender="Sam", offer="a helpful report")
        publisher = await service.create_connection(provider="instagram", account_id="business",
                                                     credentials={"access_token": "old-secret"})
        await service.verify_connection(publisher.id, evidence="manual", enabled=True)
        await db.commit()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://test") as client:
        response = await client.post("/api/auto-post/messages/generate", json={"lead_id": str(lead.id),
            "contact_id": str(contact.id), "connection_id": str(connection.id), "campaign_id": str(campaign.id), "step": 3})
        assert response.status_code == 201, response.text
        assert response.json()["status"] == "draft" and response.json()["metadata"]["manual_review"]
        assert (await client.post("/api/auto-post/discovery", json={"source": "shopee", "url": "https://shopee.co.th/store"})).status_code == 403
        publication = await client.post("/api/auto-post/publications", json={"connection_id": str(publisher.id),
            "text": "Reviewed publication", "media_type": "image", "media_url": "https://example.com/image.png"})
        assert publication.status_code == 201, publication.text
        assert "payload_ciphertext" not in publication.json()
        assert (await client.post(f"/api/auto-post/publications/{publication.json()['id']}/approve")).status_code == 200
        rotated = await client.put(f"/api/auto-post/connections/{publisher.id}", json={"credentials": {"access_token": "new-secret"}})
        assert rotated.status_code == 200, rotated.text
        assert not rotated.json()["enabled"] and rotated.json()["verified_at"] is None
        assert "new-secret" not in rotated.text
        scored = await client.post("/api/auto-post/leads", json={"name": "Public lead",
            "signals": {"channels": ["facebook", "instagram"], "country": "TH", "pain_signal": True},
            "signal_provenance": "Reviewed public business profile"})
        assert scored.status_code == 201, scored.text
        assert scored.json()["score"] == 45
        from revenue_os.services.auto_post.discovery import PublicDiscovery
        async def discover_stub(*args, **kwargs):
            return [{"name": "Discovered store", "email": None, "source": "shopee", "source_url": "https://shopee.co.th/store",
                     "source_id": "store-1", "policy_ref": "review-1", "observed_at": datetime.now(UTC).isoformat(), "consent": False}]
        monkeypatch.setattr(PublicDiscovery, "discover", discover_stub)
        discovered = await client.post("/api/auto-post/discovery", json={"source": "shopee", "url": "https://shopee.co.th/store", "import_results": True})
        assert discovered.status_code == 200, discovered.text
        assert discovered.json()["leads"][0]["metadata"]["discovery"]["source_id"] == "store-1"
        first_page = (await client.get("/api/auto-post/leads?limit=1")).json()
        second_page = (await client.get("/api/auto-post/leads?limit=1&offset=1")).json()
        assert len(first_page) == len(second_page) == 1
        assert first_page[0]["id"] != second_page[0]["id"]
        created_contact = await client.post("/api/auto-post/contacts", json={"lead_id": str(lead.id), "channel": "x", "address": "x-user"})
        contact_id = created_contact.json()["id"]
        user["role"] = "manager"
        assert (await client.post(f"/api/auto-post/contacts/{contact_id}/verify-eligibility", json={"evidence": "Permission checked", "eligible": True})).status_code == 403
        user["role"] = "admin"
        verified = await client.post(f"/api/auto-post/contacts/{contact_id}/verify-eligibility", json={"evidence": "Permission checked", "eligible": True})
        assert verified.status_code == 200, verified.text
        assert verified.json()["recipient_eligible"] is True and verified.json()["consent"] is False
        async with outreach_sessions() as db:
            other_service = OutreachService(db, "two", cipher=cipher)
            other_lead = await other_service.create_lead(name="Other tenant")
            other_contact = await other_service.create_contact(other_lead.id, channel="x", address="other-user")
            other_contact_id = other_contact.id
            await db.commit()
        assert (await client.post(f"/api/auto-post/contacts/{other_contact_id}/verify-eligibility", json={"evidence": "Permission checked", "eligible": True})).status_code == 404
