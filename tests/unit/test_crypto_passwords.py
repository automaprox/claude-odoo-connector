import pytest

from claude_odoo_connector.security.crypto import (
    CryptoError,
    SecretBox,
    constant_time_equals,
    generate_fernet_key,
    generate_token,
    hash_token,
    mask_secret,
    sign,
)
from claude_odoo_connector.security.passwords import hash_password, password_problems, verify_password


def test_secretbox_roundtrip_and_ciphertext_differs():
    box = SecretBox(generate_fernet_key())
    token = box.encrypt("mi-api-key")
    assert "mi-api-key" not in token
    assert box.decrypt(token) == "mi-api-key"


def test_secretbox_rotation():
    old, new = generate_fernet_key(), generate_fernet_key()
    token = SecretBox(old).encrypt("secreto")
    both = SecretBox(f"{new},{old}")
    rotated = both.rotate(token)
    assert SecretBox(new).decrypt(rotated) == "secreto"
    with pytest.raises(CryptoError):
        SecretBox(old).decrypt(rotated)


def test_secretbox_requires_key():
    with pytest.raises(CryptoError):
        SecretBox("")


def test_secretbox_wrong_key():
    token = SecretBox(generate_fernet_key()).encrypt("x")
    with pytest.raises(CryptoError):
        SecretBox(generate_fernet_key()).decrypt(token)


def test_tokens_and_hashes():
    t = generate_token("coc_pat")
    assert t.startswith("coc_pat_") and len(t) > 40
    assert hash_token(t) == hash_token(t) and hash_token(t) != t
    assert mask_secret("abcdef123456").endswith("3456") and "abcdef" not in mask_secret("abcdef123456")
    assert constant_time_equals("a", "a") and not constant_time_equals("a", "b")
    assert sign("v", "k") != sign("v", "k2")


def test_passwords():
    h = hash_password("Contraseña-Larga-1")
    assert h.startswith("$argon2")
    assert verify_password(h, "Contraseña-Larga-1")
    assert not verify_password(h, "otra")
    assert password_problems("corta")
    assert not password_problems("Contraseña-Larga-1")
