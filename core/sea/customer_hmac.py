"""
Pseudonymous customer HMAC. Spec L213-214, P2-NEW-2.

`pseudonymous_customer_hmac` must be a deterministic, key-rotatable identifier
for a customer. The key_version is encoded in the identifier so the analytics
layer can detect cross-rotation joins and refuse them.
"""
from __future__ import annotations

import hashlib
import hmac
from typing import Final

# Default key version. Operators rotate by changing PII_HMAC_KEY and
# PII_HMAC_KEY_VERSION in deployment config. The analytics layer rejects joins
# that mix different key_version identifiers.
DEFAULT_KEY_VERSION: Final[str] = "v1"


def hmac_customer(
    raw_pii: str,
    key: bytes,
    key_version: str = DEFAULT_KEY_VERSION,
) -> str:
    """Returns `<key_version>:<sha256-hmac-hex>` (e.g. "v1:abc123...").

    The leading version tag is the cross-rotation join detector. Phase 3+
    analytics use it to refuse mixed-version aggregations.
    """
    if not isinstance(raw_pii, str) or not raw_pii:
        raise ValueError("raw_pii must be a non-empty string")
    if not isinstance(key, (bytes, bytearray)) or not key:
        raise ValueError("key must be non-empty bytes")
    mac = hmac.new(key, raw_pii.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{key_version}:{mac}"


def parse_identifier(identifier: str) -> tuple[str, str]:
    """Inverse of hmac_customer. Returns (key_version, hex_mac)."""
    if not isinstance(identifier, str) or ":" not in identifier:
        raise ValueError("identifier must be '<version>:<hex>'")
    version, _, mac = identifier.partition(":")
    if not version or not mac:
        raise ValueError("identifier must be '<version>:<hex>' with non-empty parts")
    return version, mac


def same_rotation(a: str, b: str) -> bool:
    """True iff two identifiers share the same key_version."""
    try:
        va, _ = parse_identifier(a)
        vb, _ = parse_identifier(b)
    except ValueError:
        return False
    return va == vb
