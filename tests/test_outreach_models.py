"""Tenant integrity checked on isolated PostgreSQL databases, not shared tests."""

import uuid

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import test_migration_baseline as migration_helpers

migration_database = migration_helpers.migration_database
upgrade = migration_helpers.upgrade

NEW_TABLES = {
    "revenue_os_provider_connections",
    "revenue_os_lead_contacts",
    "revenue_os_outreach_campaigns",
    "revenue_os_outreach_messages",
    "revenue_os_outreach_suppressions",
    "revenue_os_deals",
    "revenue_os_publication_attempts",
}


@pytest.fixture(params=["orm", "migration"])
def outreach_engine(request, migration_database):
    from graxia.packages.revenue_os import models

    url, engine = migration_database
    assert hasattr(models, "ProviderConnection"), "Tenant outreach models must exist"
    if request.param == "orm":
        models.Base.metadata.create_all(engine)
    else:
        upgrade(url, "009_auto_post")
    return engine


def test_tenant_lead_email_uniqueness_and_dm_only_defaults(outreach_engine):
    from graxia.packages.revenue_os.enums import LeadStatus
    from graxia.packages.revenue_os.models import Lead

    with Session(outreach_engine) as session:
        first = Lead(tenant_id="one", email="Alice@example.test")
        session.add_all(
            [
                first,
                Lead(tenant_id="two", email="alice@example.test"),
                Lead(tenant_id="one"),
                Lead(tenant_id="one"),
                Lead(email="legacy@example.test"),
            ]
        )
        session.commit()
        assert first.sequence_paused is True
        assert first.sequence_step == 0
        assert isinstance(first.score, float)
        legacy = session.scalar(sa.select(Lead).where(Lead.email == "legacy@example.test"))
        assert legacy.tenant_id == "__legacy_unassigned__"
        with pytest.raises(IntegrityError), session.begin_nested():
            session.add(Lead(tenant_id="one", email="ALICE@example.test"))
            session.flush()
        first.status = LeadStatus.NURTURE
        first.notes = "legacy notes remain text"
        session.commit()
        assert (
            session.scalar(
                sa.text("SELECT status::text FROM revenue_os_leads WHERE id = :id"),
                {"id": first.id},
            )
            == "NURTURE"
        )


def test_composite_references_reject_cross_tenant_rows(outreach_engine):
    from graxia.packages.revenue_os.models import (
        Deal,
        Lead,
        LeadContact,
        OutreachCampaign,
        OutreachMessage,
        ProviderConnection,
        PublicationAttempt,
    )

    with Session(outreach_engine) as session:
        leads, contacts, connections, campaigns = {}, {}, {}, {}
        for tenant in ("one", "two"):
            leads[tenant] = Lead(tenant_id=tenant)
            connections[tenant] = ProviderConnection(
                tenant_id=tenant,
                provider="email",
                account_id="sender",
                credentials_ciphertext=b"encrypted",
            )
            campaigns[tenant] = OutreachCampaign(tenant_id=tenant, name="Draft")
            session.add_all([leads[tenant], connections[tenant], campaigns[tenant]])
        session.flush()
        for tenant in leads:
            contacts[tenant] = LeadContact(
                tenant_id=tenant,
                lead_id=leads[tenant].id,
                channel="email",
                address="alice@example.test",
            )
            session.add(contacts[tenant])
        session.commit()
        assert not connections["one"].enabled
        assert not contacts["one"].consent
        assert not contacts["one"].recipient_eligible
        assert not campaigns["one"].enabled
        valid = dict(
            tenant_id="one",
            lead_id=leads["one"].id,
            contact_id=contacts["one"].id,
            connection_id=connections["one"].id,
            campaign_id=campaigns["one"].id,
        )
        message = OutreachMessage(**valid, idempotency_key="once")
        session.add(message)
        session.commit()
        assert message.status == "draft" and message.direction == "out"
        assert message.attempt_count == 0
        session.add(
            OutreachMessage(
                tenant_id="two",
                lead_id=leads["two"].id,
                contact_id=contacts["two"].id,
                connection_id=connections["two"].id,
                idempotency_key="once",
            )
        )
        session.commit()
        bad_rows = [
            LeadContact(tenant_id="one", lead_id=leads["two"].id, channel="line", address="bad"),
            Deal(tenant_id="one", lead_id=leads["two"].id, title="Bad deal"),
            PublicationAttempt(
                tenant_id="one",
                connection_id=connections["two"].id,
                payload_ciphertext=b"secret",
                idempotency_key="bad",
            ),
        ]
        for field, other_id in [
            ("lead_id", leads["two"].id),
            ("contact_id", contacts["two"].id),
            ("connection_id", connections["two"].id),
            ("campaign_id", campaigns["two"].id),
        ]:
            bad_rows.append(OutreachMessage(**(valid | {field: other_id}), idempotency_key=field))
        bad_rows.append(OutreachMessage(**valid, idempotency_key="once"))
        bad_rows.append(
            Deal(tenant_id="one", lead_id=leads["one"].id, title="Negative", amount_cents=-1)
        )
        bad_rows.append(OutreachMessage(**valid, idempotency_key="bad-status", status="invalid"))
        bad_rows.append(
            ProviderConnection(
                provider="email", account_id="unscoped", credentials_ciphertext=b"encrypted"
            )
        )
        for row in bad_rows:
            with pytest.raises(IntegrityError), session.begin_nested():
                session.add(row)
                session.flush()
        for status in (
            "pending_approval",
            "queued",
            "sending",
            "unknown",
            "deferred",
            "delivered",
            "read",
        ):
            session.add(OutreachMessage(**valid, idempotency_key=status, status=status))
        for status in ("pending", "unknown", "deferred"):
            session.add(
                PublicationAttempt(
                    tenant_id="one",
                    connection_id=connections["one"].id,
                    payload_ciphertext=b"encrypted",
                    idempotency_key=status,
                    status=status,
                )
            )
        session.commit()


def test_message_contact_must_belong_to_selected_lead(outreach_engine):
    from graxia.packages.revenue_os.models import (
        Lead,
        LeadContact,
        OutreachMessage,
        ProviderConnection,
    )

    with Session(outreach_engine) as session:
        selected = Lead(tenant_id="one")
        other = Lead(tenant_id="one")
        connection = ProviderConnection(
            tenant_id="one",
            provider="email",
            account_id="sender",
            credentials_ciphertext=b"encrypted",
        )
        session.add_all([selected, other, connection])
        session.flush()
        contact = LeadContact(
            tenant_id="one",
            lead_id=other.id,
            channel="email",
            address="other@example.test",
        )
        session.add(contact)
        session.commit()
        with pytest.raises(IntegrityError):
            session.add(
                OutreachMessage(
                    tenant_id="one",
                    lead_id=selected.id,
                    contact_id=contact.id,
                    connection_id=connection.id,
                    idempotency_key="wrong-lead",
                )
            )
            session.flush()


def test_008_upgrade_preserves_legacy_lead(migration_database):
    url, engine = migration_database
    upgrade(url, "008_user_accounts")
    lead_id = uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO revenue_os_leads (id,email,score,status,notes) "
                "VALUES (:id,'old@example.test',3.5,'QUALIFIED','original notes')"
            ),
            {"id": lead_id},
        )
    upgrade(url, "009_auto_post")

    assert NEW_TABLES <= set(sa.inspect(engine).get_table_names())
    with engine.connect() as conn:
        row = conn.execute(
            sa.text(
                "SELECT tenant_id,email,score,status::text,notes,sequence_paused "
                "FROM revenue_os_leads WHERE id=:id"
            ),
            {"id": lead_id},
        ).one()
        assert tuple(row) == (
            "__legacy_unassigned__",
            "old@example.test",
            3.5,
            "QUALIFIED",
            "original notes",
            True,
        )
    upgrade(url, "009_auto_post")


def test_legacy_casefold_collisions_fail_without_modifying_rows(migration_database):
    url, engine = migration_database
    upgrade(url, "008_user_accounts")
    with engine.begin() as conn:
        for email in ("Alice@example.test", "alice@example.test"):
            conn.execute(
                sa.text(
                    "INSERT INTO revenue_os_leads (id,email,score,status) "
                    "VALUES (:id,:email,0,'NEW')"
                ),
                {"id": uuid.uuid4(), "email": email},
            )
    with pytest.raises(
        AssertionError, match="case-fold collisions require explicit reconciliation"
    ):
        upgrade(url, "009_auto_post")
    assert "tenant_id" not in {
        column["name"] for column in sa.inspect(engine).get_columns("revenue_os_leads")
    }
    with engine.connect() as conn:
        assert conn.scalar(sa.text("SELECT count(*) FROM revenue_os_leads")) == 2
        assert (
            conn.scalar(sa.text("SELECT version_num FROM alembic_version")) == "008_user_accounts"
        )
