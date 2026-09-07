"""Versioned AES-GCM envelopes bound to tenant, record, and data purpose."""
from __future__ import annotations

import json
import os
from collections.abc import Callable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from ..sea.secrets import get_master_key


class EncryptionError(ValueError):
    """An envelope or its key cannot be used safely."""


class EnvelopeCipher:
    """Load master keys from the secrets backend, never persist them with rows.

    Each envelope contains version(1), random HKDF salt(16), GCM nonce(12),
    ciphertext and authentication tag. Rotation decrypts with the previous backend
    and encrypts with the new backend in a controlled transaction.
    """

    def __init__(self, key_loader: Callable[[], bytes] = get_master_key) -> None:
        self._key_loader = key_loader

    @staticmethod
    def _aad(tenant_id: str, record_id: str, purpose: str) -> bytes:
        if not all(isinstance(v, str) and v.strip() for v in (tenant_id, record_id, purpose)):
            raise EncryptionError("tenant, record and purpose are required")
        return json.dumps(["outreach-v1", tenant_id, record_id, purpose],
                          separators=(",", ":")).encode()

    def _key(self, salt: bytes, aad: bytes) -> bytes:
        try:
            master = self._key_loader()
        except Exception:
            raise EncryptionError("encryption key unavailable") from None
        if not isinstance(master, bytes) or len(master) != 32:
            raise EncryptionError("encryption key must contain 32 bytes")
        return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt, info=aad).derive(master)

    def encrypt(self, plaintext: bytes, *, tenant_id: str, record_id: str, purpose: str) -> bytes:
        aad = self._aad(tenant_id, record_id, purpose)
        salt, nonce = os.urandom(16), os.urandom(12)
        return b"\x01" + salt + nonce + AESGCM(self._key(salt, aad)).encrypt(nonce, plaintext, aad)

    def decrypt(self, envelope: bytes, *, tenant_id: str, record_id: str, purpose: str) -> bytes:
        aad = self._aad(tenant_id, record_id, purpose)
        if len(envelope) < 45 or envelope[0] != 1:
            raise EncryptionError("invalid encryption envelope")
        salt, nonce, ciphertext = envelope[1:17], envelope[17:29], envelope[29:]
        try:
            return AESGCM(self._key(salt, aad)).decrypt(nonce, ciphertext, aad)
        except InvalidTag:
            raise EncryptionError("envelope authentication failed") from None
