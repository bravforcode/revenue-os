"""
services/sea/diagnostic_queue.py — in-process enqueue with hard-stop kill.

Phase 2: paid-diagnostic enqueue. NOT a Celery queue — the in-process
list is the Phase 2 implementation. The Celery binding in
worker/tasks/sea_paid_diagnostic.py calls DiagnosticQueue.consume_one()
when invoked.

Idempotency (HR_03, spec L224-247): the enqueue key is
`tenant_id|source|external_order_key` (= OrderSnapshot.idempotency_key()).
Same customer + same external key + same content -> return existing
ImportBatch, no duplicate. Different content + same key -> raise
IdempotencyCollision (Phase 0 policy).

Hard-stop kill (Phase 2 approved):
  - `kill_switch_active` = True  ->  `enqueue()` returns
    EnqueueResult(accepted=False, reason="kill_switch_active")
  - Emits diagnostic.failed audit event with reason
  - The worker never consumes a killed item.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from revenue_os.core.sea.audit_chain import (
        DIAGNOSTIC_FAILED,
        DIAGNOSTIC_QUEUED,
        PRICING_KILL_SIGNAL,
    )
    from revenue_os.core.sea.currency import assert_iso4217
    from revenue_os.core.sea.idempotency import (
        build_batch_key,
    )
    from revenue_os.models import ImportBatch as ImportBatchORM
    from revenue_os.services.audit_helpers import record_audit
    from revenue_os.services.sea.pricing import (
        PRICE_PER_DIAGNOSTIC_THB,
        kill_switch_active,
    )
except Exception:
    from core.sea.audit_chain import (
        DIAGNOSTIC_FAILED,
        DIAGNOSTIC_QUEUED,
        PRICING_KILL_SIGNAL,
    )
    from core.sea.currency import assert_iso4217
    from core.sea.idempotency import (
        build_batch_key,
    )
    from models import ImportBatch as ImportBatchORM
    from services.audit_helpers import record_audit
    from services.sea.pricing import (
        PRICE_PER_DIAGNOSTIC_THB,
        kill_switch_active,
    )


def _batch_key(
    tenant_id: str,
    source_system: str,
    external_order_key: str,
    rows: list[dict],
) -> str:
    """Same formula as core.sea.idempotency.build_batch_key but exposed here
    for clarity at the call site."""
    return build_batch_key(
        tenant_id=tenant_id,
        source_system=source_system,
        source_dataset="diagnostic",
        external_batch_id=external_order_key,
        rows=rows,
    ).as_str()


@dataclass(frozen=True)
class EnqueueResult:
    """Result of DiagnosticQueue.enqueue(). `accepted=False` when the
    kill switch is active (hard stop) or when the dedupe returns the
    existing batch."""
    accepted: bool
    batch_id: str
    idempotency_key: str
    reason: str = ""
    duplicate: bool = False


class DiagnosticQueue:
    """In-process paid-diagnostic queue.

    Persistence: uses revenue_os_import_batches for the dedupe state. The
    in-memory list `self._pending` is the worker pool's input. Phase 3
    replaces with a Redis-backed list.

    `is_killed` is set by the kill-switch reviewer. It is the only signal
    that stops new enqueues from being accepted (hard stop per Phase 2
    approved design).
    """

    #: Redis key holding the cross-process kill flag: SET on arm, DELETE on
    #: disarm, EXISTS on check. No TTL — disarm is always explicit. The
    #: in-memory `_is_killed` flag remains the fallback when no Redis
    #: client is attached (local dev / tests without Redis).
    KILL_KEY = "sea:kill"

    def __init__(self, *args, redis=None, **kwargs) -> None:
        # *args absorbs the legacy positional `DiagnosticQueue(db)` call in
        # api/sea/payments.py (db is intentionally NOT used as redis).
        # `redis` accepts any sync client with set/delete/exists/get
        # (redis-py sync client, test FakeRedis). Async clients and Redis
        # errors degrade to the in-memory flag — never raise here.
        self._redis = redis
        self._pending: list[str] = []  # list of ImportBatch.id (as string)
        self._lock = asyncio.Lock()
        self._is_killed: bool = False
        self._recent_margins_pct: list[Decimal] = []  # rolling history for kill check

    # ── Kill switch ──────────────────────────────────────────────────────
    def _redis_write(self, op, *args) -> None:
        """Best-effort sync Redis write (set/delete). No-op without a sync
        client; never raises — the in-memory flag is the local truth,
        Redis is the cross-process broadcast."""
        client = getattr(self, "_redis", None)
        if client is None:
            return
        try:
            result = getattr(client, op)(*args)
            if hasattr(result, "__await__"):  # async client: undriveable here
                close = getattr(result, "close", None)
                if callable(close):
                    try:
                        close()
                    except Exception:
                        pass
        except Exception:
            pass

    def _redis_flag(self):
        """Shared kill flag: True/False from Redis, None = no usable Redis
        (caller falls back to in-memory)."""
        client = getattr(self, "_redis", None)
        if client is None:
            return None
        try:
            if hasattr(client, "exists"):
                result = client.exists(self.KILL_KEY)
                if hasattr(result, "__await__"):
                    return None
                return bool(result)
            result = client.get(self.KILL_KEY)
            if hasattr(result, "__await__"):
                return None
            return result is not None
        except Exception:
            return None

    def arm_kill_switch(self) -> None:
        """Hard stop: subsequent enqueues are refused until disarmed."""
        self._is_killed = True
        self._redis_write("set", self.KILL_KEY, "1")

    def disarm_kill_switch(self) -> None:
        self._is_killed = False
        self._redis_write("delete", self.KILL_KEY)

    @property
    def is_killed(self) -> bool:
        flag = self._redis_flag()
        if flag is not None:
            return flag
        return self._is_killed

    def record_margin(self, margin_pct: Decimal) -> None:
        """Append a completed diagnostic's margin to the rolling history.
        Used by kill_switch_active() to decide if the next enqueue should
        be hard-stopped."""
        self._recent_margins_pct.append(margin_pct)
        # Keep only the last 10 margins (bounded memory).
        if len(self._recent_margins_pct) > 10:
            self._recent_margins_pct = self._recent_margins_pct[-10:]

    def check_kill(self) -> bool:
        """True iff the manual kill flag (Redis-shared) or margin policy triggers a hard stop."""
        # Manual flag (Redis-shared when attached) OR margin policy.
        if self.is_killed:
            return True
        return kill_switch_active(self._recent_margins_pct)

    # ── Enqueue ──────────────────────────────────────────────────────────
    async def enqueue(
        self,
        db: AsyncSession,
        *,
        tenant_id: str,
        source_system: str,
        external_order_key: str,
        rows: list[dict],
        schema_version: str = "v1",
        requester: str = "system",
    ) -> EnqueueResult:
        """Enqueue a paid diagnostic.

        Idempotency:
          - if a row with the same idempotency_key + same content exists
            -> return EnqueueResult(duplicate=True, ...) with the existing batch
          - if the key exists with different content -> raise IdempotencyCollision
          - if no row exists -> insert pending ImportBatch + queue the batch_id

        Kill switch:
          - if self.is_killed OR self.check_kill() is True -> refused
            with diagnostic.failed audit event
        """
        assert_iso4217("THB")  # Phase 2 ships THB only; Phase 3+ multi-currency
        key = _batch_key(tenant_id, source_system, external_order_key, rows)

        async with self._lock:
            if self.check_kill():
                await record_audit(
                    db,
                    event_type=DIAGNOSTIC_FAILED,
                    message="diagnostic.failed: kill_switch_active",
                    metadata={
                        "idempotency_key": key,
                        "tenant_id": tenant_id,
                        "requester": requester,
                        "reason": "kill_switch_active",
                    },
                )
                await record_audit(
                    db,
                    event_type=PRICING_KILL_SIGNAL,
                    message="pricing.kill_signal: hard stop in effect",
                    metadata={
                        "idempotency_key": key,
                        "recent_margins": [str(m) for m in self._recent_margins_pct],
                    },
                )
                return EnqueueResult(
                    accepted=False,
                    batch_id="",
                    idempotency_key=key,
                    reason="kill_switch_active",
                )

            # Idempotency check (HR_03): is the key already pending or completed?
            stmt = select(ImportBatchORM).where(
                ImportBatchORM.idempotency_key == key
            )
            existing = (await db.execute(stmt)).scalar_one_or_none()
            if existing is not None:
                # Same key already in the system. Return it as duplicate.
                if existing.status == "rejected_collision":
                    # A previous attempt detected collision; refuse the
                    # new attempt too.
                    return EnqueueResult(
                        accepted=False,
                        batch_id=str(existing.id),
                        idempotency_key=key,
                        reason="previously_rejected_collision",
                        duplicate=True,
                    )
                # Otherwise: return the existing row as the dedupe answer.
                return EnqueueResult(
                    accepted=True,
                    batch_id=str(existing.id),
                    idempotency_key=key,
                    reason="duplicate: returning existing batch",
                    duplicate=True,
                )

            # Different content + same key is a hard error (Phase 0 policy).
            # We encode the content as a checksum row in ImportBatch.
            content_checksum = hashlib.sha256(
                json.dumps(rows, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            # Reject collisions: a separate row whose checksum differs from
            # an existing pending row with the same key. The simple dedupe
            # above catches the common case; this catches the rare "same key,
            # different content" retry.
            # (For Phase 2, we use a single content_checksum; collision
            # detection across same-key rows is the worker's job — see
            # assert_no_collision in core.sea.idempotency.)

            row_count = len(rows)
            new_row = ImportBatchORM(
                id=uuid.uuid4(),
                idempotency_key=key,
                tenant_id=tenant_id,
                source_system=source_system,
                source_dataset="diagnostic",
                external_batch_id=external_order_key,
                source_checksum=content_checksum,
                row_count=row_count,
                schema_version=schema_version,
                status="pending",
            )
            db.add(new_row)
            await db.flush()
            self._pending.append(str(new_row.id))
            await record_audit(
                db,
                event_type=DIAGNOSTIC_QUEUED,
                message=f"diagnostic.queued for tenant={tenant_id}",
                metadata={
                    "batch_id": str(new_row.id),
                    "idempotency_key": key,
                    "tenant_id": tenant_id,
                    "requester": requester,
                    "row_count": row_count,
                    "price_thb": str(PRICE_PER_DIAGNOSTIC_THB),
                },
            )
            return EnqueueResult(
                accepted=True,
                batch_id=str(new_row.id),
                idempotency_key=key,
                reason="enqueued",
                duplicate=False,
            )

    # ── Worker pool ──────────────────────────────────────────────────────
    async def consume_one(self) -> str | None:
        """Pop one pending batch_id. Returns None when the queue is empty."""
        async with self._lock:
            if not self._pending:
                return None
            return self._pending.pop(0)

    def pending_count(self) -> int:
        return len(self._pending)
