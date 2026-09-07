import pytest

from revenue_os.services.auto_post.crypto import EncryptionError, EnvelopeCipher


def test_roundtrip_is_randomized_and_contains_no_plaintext():
    cipher = EnvelopeCipher(lambda: b"a" * 32)
    args = {"tenant_id": "a", "record_id": "connection-1", "purpose": "credentials"}
    first = cipher.encrypt(b"sensitive-secret", **args)
    second = cipher.encrypt(b"sensitive-secret", **args)
    assert first != second
    assert b"sensitive-secret" not in first
    assert cipher.decrypt(first, **args) == b"sensitive-secret"


@pytest.mark.parametrize("field,value", [("tenant_id", "b"), ("record_id", "2"), ("purpose", "message")])
def test_ciphertext_cannot_be_moved_between_tenants_records_or_purposes(field, value):
    cipher = EnvelopeCipher(lambda: b"a" * 32)
    args = {"tenant_id": "a", "record_id": "1", "purpose": "credentials"}
    encrypted = cipher.encrypt(b"secret", **args)
    with pytest.raises(EncryptionError):
        cipher.decrypt(encrypted, **{**args, field: value})


def test_tampered_ciphertext_fails_without_leaking_payload():
    cipher = EnvelopeCipher(lambda: b"a" * 32)
    args = {"tenant_id": "a", "record_id": "1", "purpose": "message"}
    encrypted = bytearray(cipher.encrypt(b"secret", **args))
    encrypted[-1] ^= 1
    with pytest.raises(EncryptionError, match="authentication failed") as exc:
        cipher.decrypt(bytes(encrypted), **args)
    assert "secret" not in str(exc.value)


def test_rotated_key_requires_reencryption_with_previous_key():
    old, new = EnvelopeCipher(lambda: b"a" * 32), EnvelopeCipher(lambda: b"b" * 32)
    args = {"tenant_id": "a", "record_id": "1", "purpose": "credentials"}
    encrypted = old.encrypt(b"secret", **args)
    with pytest.raises(EncryptionError):
        new.decrypt(encrypted, **args)
    rotated = new.encrypt(old.decrypt(encrypted, **args), **args)
    assert new.decrypt(rotated, **args) == b"secret"


@pytest.mark.parametrize("envelope", [b"", b"invalid", b"\x02"+b"x"*60])
def test_invalid_envelope_fails(envelope):
    with pytest.raises(EncryptionError):
        EnvelopeCipher(lambda: b"a"*32).decrypt(envelope, tenant_id="a", record_id="1", purpose="message")


def test_missing_key_and_blank_tenant_fail_closed():
    with pytest.raises(EncryptionError):
        EnvelopeCipher(lambda: b"").encrypt(b"secret", tenant_id="a", record_id="1", purpose="message")
    with pytest.raises(EncryptionError):
        EnvelopeCipher(lambda: b"a"*32).encrypt(b"secret", tenant_id="", record_id="1", purpose="message")
