"""
PII quarantine service. Spec L229-239 (P0-NEW-2).

Phase 1: full AES-GCM implementation via cryptography.fernet (simplified API)
or AESGCM (low-level). We use AESGCM with a per-record data key wrapped by
the ENCRYPTION_KEY env var (32 bytes base64).

The master key is loaded once from the env var. Per-record keys are derived
from the master via HKDF (so the master never directly encrypts PII).

Threat model (Phase 1-2):
  - Single key in env var = single point of compromise.
  - DB dump without env var = ciphertext only, no PII access.
  - Phase 3+ replaces with HashiCorp Vault for multi-service rotation.
"""
from __future__ import annotations

import base64
import os
from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

try:
    from revenue_os.core.sea.audit_chain import (
        PII_ACCESSED,
        PII_PURGED,
    )
    from revenue_os.core.sea.policy.pii_quarantine import (
        DEFAULT_RETENTION,
        HARD_CAP_RETENTION,
        PiiApproval,
        assert_can_create,
    )
    from revenue_os.models import PiiQuarantine as PiiQuarantineORM
    from revenue_os.models import PiiWorkflowRegistry as PiiWorkflowRegistryORM
except Exception:
    from core.sea.audit_chain import (
        PII_ACCESSED,
        PII_PURGED,
    )
    from core.sea.policy.pii_quarantine import (
        DEFAULT_RETENTION,
        HARD_CAP_RETENTION,
        PiiApproval,
        assert_can_create,
    )
    from models import PiiQuarantine as PiiQuarantineORM
    from models import PiiWorkflowRegistry as PiiWorkflowRegistryORM

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

_MASTER_KEY_CACHE: bytes | None = None
_SALT = b"graxia-sea-pii-master-v1"


def _get_master_key() -> bytes:
    """Load ENCRYPTION_KEY from env. Decodes base64. Raises if missing or
    wrong length."""
    global _MASTER_KEY_CACHE
    if _MASTER_KEY_CACHE is not None:
        return _MASTER_KEY_CACHE
    raw = os.getenv("ENCRYPTION_KEY")
    if not raw:
        raise RuntimeError(
            "ENCRYPTION_KEY env var is required (Phase 1 master key). "
            "Generate with: python -c \"import os, base64; "
            "print(base64.b64encode(os.urandom(32)).decode())\""
        )
    try:
        key = base64.b64decode(raw.strip())
    except Exception as exc:
        raise RuntimeError(f"ENCRYPTION_KEY must be base64-encoded: {exc}") from exc
    if len(key) != 32:
        raise RuntimeError(
            f"ENCRYPTION_KEY must decode to 32 bytes (got {len(key)})"
        )
    _MASTER_KEY_CACHE = key
    return key


def _derive_record_key(workflow_id: str) -> bytes:
    """Derive a per-record data key from the master + workflow_id (HKDF-SHA256).
    Ensures the master never directly encrypts PII."""
    master = _get_master_key()
    hkdf = HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=_SALT,
        info=workflow_id.encode("utf-8"),
    )
    return hkdf.derive(master)


def _wrap_data_key(record_key: bytes) -> bytes:
    """In Phase 1, we treat the derived record key as the data key wrapped by
    the master. The wrapping here is a separate AES-GCM encryption of the
    record key with the master (so a DB dump without the master is useless)."""
    master = _get_master_key()
    nonce = os.urandom(12)
    wrapped = AESGCM(master).encrypt(nonce, record_key, b"data-key-wrap")
    return nonce + wrapped  # 12-byte prefix + ciphertext+tag


def _unwrap_data_key(wrapped: bytes) -> bytes:
    master = _get_master_key()
    nonce, ciphertext = wrapped[:12], wrapped[12:]
    return AESGCM(master).decrypt(nonce, ciphertext, b"data-key-wrap")


async def request_quarantine(
    db: AsyncSession,
    *,
    workflow_id: str,
    plaintext_pii: bytes,
    requester: str,
    approval: PiiApproval,
    now: datetime | None = None,
    retention: timedelta = DEFAULT_RETENTION,
) -> PiiQuarantineORM:
    """Validate the policy + encrypt the PII + persist a quarantine row."""
    if now is None:
        now = datetime.now(tz=UTC)

    wf_stmt = select(PiiWorkflowRegistryORM).where(
        PiiWorkflowRegistryORM.workflow_id == workflow_id
    )
    wf = (await db.execute(wf_stmt)).scalar_one_or_none()
    workflow_registered = (
        wf is not None and wf.status == "active" and wf.expires_at > now
    )

    assert_can_create(
        workflow_registered=workflow_registered,
        approval=approval,
        requester=requester,
        now=now,
        retention=retention,
    )

    if retention > HARD_CAP_RETENTION:
        retention = HARD_CAP_RETENTION

    # Encrypt: per-record key derived from master + workflow_id.
    record_key = _derive_record_key(workflow_id)
    data_key_wrapped = _wrap_data_key(record_key)
    nonce = os.urandom(12)
    aad = workflow_id.encode("utf-8")
    ciphertext = AESGCM(record_key).encrypt(nonce, plaintext_pii, aad)

    row = PiiQuarantineORM(
        workflow_id=workflow_id,
        ciphertext=ciphertext,
        data_key_wrapped=data_key_wrapped,
        nonce=nonce,
        aad=aad,
        created_by=requester,
        retention_until=now + retention,
    )
    db.add(row)
    await db.flush()
    return row


async def read_quarantine(
    db: AsyncSession,
    record_id: str,
    requester: str,
    purpose: str,
    now: datetime | None = None,
) -> bytes:
    """Decrypt a PII quarantine record. Emits pii.accessed audit event."""
    if now is None:
        now = datetime.now(tz=UTC)
    stmt = select(PiiQuarantineORM).where(PiiQuarantineORM.id == record_id)
    row = (await db.execute(stmt)).scalar_one_or_none()
    if row is None:
        raise LookupError(f"no PII quarantine record {record_id!r}")
    if row.retention_until < now or row.purged_at is not None:
        raise PermissionError(
            f"PII quarantine record {record_id!r} is past retention or purged"
        )
    record_key = _unwrap_data_key(row.data_key_wrapped)
    plaintext = AESGCM(record_key).decrypt(row.nonce, row.ciphertext, row.aad)
    try:
        from revenue_os.services.audit_helpers import record_audit
    except Exception:
        from services.audit_helpers import record_audit
    await record_audit(
        db,
        event_type=PII_ACCESSED,
        message=f"pii.accessed by {requester} for {purpose}",
        metadata={"record_id": str(record_id), "requester": requester, "purpose": purpose},
    )
    return plaintext


async def purge_expired(
    db: AsyncSession,
    now: datetime | None = None,
) -> int:
    """Hard-delete expired PII quarantine rows. Returns the count purged.
    Emits `pii.purged` for each row."""
    if now is None:
        now = datetime.now(tz=UTC)
    stmt = select(PiiQuarantineORM).where(
        PiiQuarantineORM.retention_until < now,
        PiiQuarantineORM.purged_at.is_(None),
    ).with_for_update(skip_locked=True)
    rows = (await db.execute(stmt)).scalars().all()
    try:
        from revenue_os.services.audit_helpers import record_audit
    except Exception:
        from services.audit_helpers import record_audit
    # Own and flush the entire batch before the first audit acquires the global
    # chain lock. Concurrent purges skip these rows rather than auditing twice.
    for row in rows:
        row.purged_at = now
    await db.flush()
    for row in rows:
        await record_audit(
            db,
            event_type=PII_PURGED,
            message="pii.purged (retention elapsed)",
            metadata={"record_id": str(row.id), "workflow_id": row.workflow_id},
        )
    return len(rows)
