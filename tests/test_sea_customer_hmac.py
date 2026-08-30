"""
test_sea_customer_hmac.py — spec L213-214 pseudonymous customer HMAC + P2-NEW-2.

The HMAC key is rotatable; key_version is encoded in the identifier so the
analytics layer can detect cross-rotation joins.
"""
from __future__ import annotations

import pytest

from core.sea.customer_hmac import (
    DEFAULT_KEY_VERSION,
    hmac_customer,
    parse_identifier,
    same_rotation,
)


KEY = b"phase0-master-key-32-bytes-long!"


def test_default_key_version():
    assert DEFAULT_KEY_VERSION == "v1"


def test_hmac_customer_produces_versioned_identifier():
    ident = hmac_customer("alice@example.com", KEY)
    assert ident.startswith("v1:")
    assert len(ident.split(":", 1)[1]) == 64  # SHA-256 hex


def test_hmac_is_deterministic():
    a = hmac_customer("alice@example.com", KEY)
    b = hmac_customer("alice@example.com", KEY)
    assert a == b


def test_hmac_different_inputs_differ():
    a = hmac_customer("alice@example.com", KEY)
    b = hmac_customer("bob@example.com", KEY)
    assert a != b


def test_hmac_different_keys_differ():
    a = hmac_customer("alice@example.com", KEY)
    b = hmac_customer("alice@example.com", KEY + b"x")
    assert a != b


def test_parse_identifier_roundtrip():
    ident = hmac_customer("alice@example.com", KEY)
    version, mac = parse_identifier(ident)
    assert version == "v1"
    assert len(mac) == 64


def test_same_rotation_true():
    a = hmac_customer("x", KEY)
    b = hmac_customer("y", KEY)
    assert same_rotation(a, b)


def test_same_rotation_false_across_versions():
    a = hmac_customer("x", KEY, key_version="v1")
    b = hmac_customer("x", KEY + b"rotated", key_version="v2")
    assert not same_rotation(a, b)


def test_empty_input_rejected():
    with pytest.raises(ValueError):
        hmac_customer("", KEY)
    with pytest.raises(ValueError):
        hmac_customer("x", b"")


def test_invalid_identifier_parse():
    with pytest.raises(ValueError):
        parse_identifier("no-colon")
    with pytest.raises(ValueError):
        parse_identifier(":just-mac")
    with pytest.raises(ValueError):
        parse_identifier("version:")
