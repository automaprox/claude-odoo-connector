"""Cifrado simétrico de credenciales (API keys de Odoo) con Fernet (AES-128-CBC + HMAC-SHA256).

Se usa ``MultiFernet`` para permitir la rotación de claves: la primera clave de
``COC_ENCRYPTION_KEYS`` cifra y todas las claves descifran. ``rotate`` re-cifra un token
con la clave principal.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from cryptography.fernet import Fernet, InvalidToken, MultiFernet


class CryptoError(Exception):
    pass


class SecretBox:
    def __init__(self, keys: str | list[str]):
        if isinstance(keys, str):
            keys = [k.strip() for k in keys.split(",") if k.strip()]
        if not keys:
            raise CryptoError("No hay claves de cifrado configuradas (COC_ENCRYPTION_KEYS).")
        try:
            self._fernet = MultiFernet([Fernet(k.encode()) for k in keys])
        except (ValueError, TypeError) as exc:
            raise CryptoError(
                "Clave de cifrado inválida: debe ser una clave Fernet (base64 de 32 bytes)."
            ) from exc

    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except InvalidToken as exc:
            raise CryptoError(
                "No se pudo descifrar el secreto (¿clave de cifrado rotada o incorrecta?)."
            ) from exc

    def rotate(self, token: str) -> str:
        return self._fernet.rotate(token.encode()).decode()


def generate_fernet_key() -> str:
    return Fernet.generate_key().decode()


def generate_token(prefix: str, nbytes: int = 32) -> str:
    """Token aleatorio con prefijo identificable (facilita detectar fugas con escáneres de secretos)."""
    return f"{prefix}_{secrets.token_urlsafe(nbytes)}"


def hash_token(token: str) -> str:
    """Hash SHA-256 para almacenar tokens de alta entropía (no se usa para contraseñas)."""
    return hashlib.sha256(token.encode()).hexdigest()


def mask_secret(secret: str | None, visible: int = 4) -> str:
    if not secret:
        return ""
    if len(secret) <= visible * 2:
        return "•" * 8
    return f"{secret[:visible]}••••••••{secret[-visible:]}"


def sign(value: str, key: str) -> str:
    return hmac.new(key.encode(), value.encode(), hashlib.sha256).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())
