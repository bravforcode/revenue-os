"""
test_sea_pii_crypto.py — Phase 1 AES-GCM crypto path for PII quarantine.

Spec L229-239: per-record data key derived from master, wrapped, encrypted
with AES-GCM. Round-trip decryption works. Without the master key, the
ciphertext is opaque.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import pytest
import pytest_asyncio

# Set ENCRYPTION_KEY BEFORE importing the service (so _MASTER_KEY_CACHE
# picks it up).
os.environ.setdefault(
    "ENCRYPTION_KEY",
    "pl36yqqi8nHd605vMMWSSoCLfIIxOMBOpcI2SM88Q88=",
)

from revenue_os.core.sea.policy.pii_quarantine import PiiApproval
from revenue_os.services.sea import pii_quarantine_service as svc


# Reuse the conftest's test_engine fixture (creates DB schema once per session).
from tests.conftest import test_engine  # noqa: F401


WORKFLOW_ID = "test-workflow-1"


def _approval() -> PiiApproval:
    now = datetime.now(tz=timezone.utc)
    return PiiApproval(
        graxia_operator="alice",
        compliance_reviewer="bob",
        approved_at=now,
        expires_at=now + timedelta(days=30),
    )


def test_master_key_loaded_from_env():
    key = svc._get_master_key()
    assert len(key) == 32


def test_derive_record_key_differs_per_workflow():
    k1 = svc._derive_record_key("workflow-A")
    k2 = svc._derive_record_key("workflow-B")
    assert k1 != k2
    assert len(k1) == 32
    assert len(k2) == 32


def test_derive_record_key_deterministic_per_workflow():
    k1 = svc._derive_record_key("workflow-A")
    k2 = svc._derive_record_key("workflow-A")
    assert k1 == k2


def test_wrap_unwrap_round_trip():
    record_key = svc._derive_record_key("test-workflow")
    wrapped = svc._wrap_data_key(record_key)
    assert wrapped != record_key
    unwrapped = svc._unwrap_data_key(wrapped)
    assert unwrapped == record_key


def test_aes_gcm_round_trip_via_module_functions():
    """Encrypt then decrypt a payload; should match."""
    import os as _os
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    record_key = svc._derive_record_key("test-workflow")
    nonce = _os.urandom(12)
    plaintext = b"hello-PII-12345"
    aad = b"test-workflow"
    ciphertext = AESGCM(record_key).encrypt(nonce, plaintext, aad)
    decrypted = AESGCM(record_key).decrypt(nonce, ciphertext, aad)
    assert decrypted == plaintext


# ── DB round-trip tests (require a DB session) ───────────────────────────


@pytest_asyncio.fixture
async def db_session(test_engine):
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
    Session = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with Session() as db:
        yield db


@pytest_asyncio.fixture
async def workflow_registered(db_session):
    """Insert a PiiWorkflowRegistry row so request_quarantine passes the
    workflow_registered=True check."""
    from revenue_os.models import PiiWorkflowRegistry
    now = datetime.now(tz=timezone.utc)
    row = PiiWorkflowRegistry(
        workflow_id=WORKFLOW_ID,
        legal_basis="test data",
        created_by="tester",
        approver_graxia_operator="alice",
        approver_compliance_reviewer="bob",
        approved_at=now,
        expires_at=now + timedelta(days=30),
        status="active",
    )
    db_session.add(row)
    await db_session.flush()
    yield row


async def test_request_quarantine_writes_encrypted_row(db_session, workflow_registered):
    plaintext = b"customer-pii-payload-xyz"
    row = await svc.request_quarantine(
        db_session,
        workflow_id=WORKFLOW_ID,
        plaintext_pii=plaintext,
        requester="carol",
        approval=_approval(),
    )
    # The row's ciphertext must NOT contain the plaintext bytes.
    assert plaintext not in row.ciphertext
    assert len(row.ciphertext) > 0
    assert len(row.nonce) == 12
    assert row.workflow_id == WORKFLOW_ID


async def test_request_quarantine_raises_without_workflow(db_session):
    now = datetime.now(tz=timezone.utc)
    with pytest.raises(Exception):  # WorkflowNotRegistered
        await svc.request_quarantine(
            db_session,
            workflow_id="nonexistent-workflow-id-9999",
            plaintext_pii=b"x",
            requester="carol",
            approval=_approval(),
        )
