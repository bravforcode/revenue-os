"""
Idempotency key builder + collision check.

Spec L224-247: Import idempotency key is
`tenant_id + source_system + source_dataset + external_batch_id + source_checksum`.
Snapshot rows additionally require `tenant_id + source_system + external_key + source_version`.

HR_03: same content + same key = return original; different content + same key
= reject with idempotency_collision. Never silently overwrite, never silently
extend. emit `import.rejected` audit event on collision.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Any


@dataclass(frozen=True)
class IdempotencyKey:
    """Materialized idempotency key for an import batch."""
    tenant_id: str
    source_system: str
    source_dataset: str
    external_batch_id: str
    source_checksum: str

    def as_str(self) -> str:
        return f"{self.tenant_id}|{self.source_system}|{self.source_dataset}|{self.external_batch_id}|{self.source_checksum}"


class IdempotencyCollision(Exception):
    """Raised when an incoming batch has the same idempotency key as a
    previous batch but different content. Per spec L241-247."""

    def __init__(self, key: str, reason: str):
        self.key = key
        self.reason = reason
        super().__init__(f"idempotency_collision for key {key!r}: {reason}")


def compute_batch_checksum(rows: list[dict]) -> str:
    """Stable SHA-256 hex of a batch's rows. Deterministic across runs and
    Python versions because we use json.dumps with sort_keys + canonical Decimal
    serialization via str()."""
    canonical = json.dumps(
        rows,
        sort_keys=True,
        separators=(",", ":"),
        default=_json_default,
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _json_default(obj: Any) -> Any:
    if isinstance(obj, Decimal):
        return str(obj)  # canonical string form
    raise TypeError(f"non-serializable: {type(obj).__name__}")


def build_batch_key(
    tenant_id: str,
    source_system: str,
    source_dataset: str,
    external_batch_id: str,
    rows: list[dict],
) -> IdempotencyKey:
    """Build an IdempotencyKey. The checksum is derived from the rows so that
    the same key with different content is detectable."""
    return IdempotencyKey(
        tenant_id=tenant_id,
        source_system=source_system,
        source_dataset=source_dataset,
        external_batch_id=external_batch_id,
        source_checksum=compute_batch_checksum(rows),
    )


def assert_no_collision(
    new_key: IdempotencyKey,
    new_rows: list[dict],
    previous: tuple[IdempotencyKey, list[dict]] | None,
) -> None:
    """Idempotency policy per spec L241-247:

    - previous is None: accept (first time we see this batch)
    - same key + byte-identical content: accept (return original is the caller's job)
    - same key + different content: raise IdempotencyCollision
    """
    if previous is None:
        return
    prev_key, prev_rows = previous
    if new_key.as_str() != prev_key.as_str():
        return  # different key; not a collision concern
    if new_rows == prev_rows:
        return  # byte-identical; caller should return original
    raise IdempotencyCollision(
        new_key.as_str(),
        "same key but different row content; never silently overwrite or extend",
    )
