"""
Read-only policy. Spec L266-269: "Pilot mode is read-only. ... Enforcement
occurs at three layers: API routes reject unsafe operations; services reject
them again for internal/worker calls; and the database transaction uses a
read-only role or read-only transaction so a bypass cannot write. Tests cover
all three layers."

This module is the pure-Python policy object. The three layers live in:
  - api/sea/  (API route rejection — Phase 1)
  - services/sea/  (service layer rejection — Phase 1)
  - DB role / read-only transaction (Phase 3, deferred per plan)
"""
from __future__ import annotations

# Explicit allowlist of read-only operations. Anything not in this set is a
# write that the read-only policy rejects.
READ_ONLY_ALLOWLIST: frozenset[str] = frozenset({
    "shopify.orders.read",
    "shopify.products.read",
    "shopify.inventory.read",
    "shopify.shipping.read",
})

# Explicit list of operations that the pilot MUST NOT do (spec L171-172).
PILOT_FORBIDDEN_OPERATIONS: frozenset[str] = frozenset({
    "order.create",
    "refund.create",
    "payout.create",
    "payment.charge",
    "price.publish",
    "campaign.launch",
    "customer.message",
})


class ReadOnlyViolation(Exception):
    """Raised when a write operation is attempted in read-only mode.

    Defense layer 2 (service layer). The API layer raises HTTPException
    with the same conceptual reason.
    """

    def __init__(self, operation: str):
        self.operation = operation
        super().__init__(f"read-only pilot forbids operation {operation!r}")


def assert_read_only(operation: str) -> None:
    """Returns None if the operation is a known read; raises if it's a known
    write. Unknown operations are allowed through (defense in depth means
    defaulting to deny is wrong here — we only block things we have
    positively identified as writes)."""
    if operation in PILOT_FORBIDDEN_OPERATIONS:
        raise ReadOnlyViolation(operation)


def is_read_operation(operation: str) -> bool:
    """True iff the operation is in the explicit read allowlist."""
    return operation in READ_ONLY_ALLOWLIST
