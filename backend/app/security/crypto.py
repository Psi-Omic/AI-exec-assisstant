"""Password hashing, token hashing, purchase-token encryption and account-id obfuscation."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from ..config import get_settings

_ph = PasswordHasher()  # Argon2id with library defaults


def hash_password(password: str) -> str:
    return _ph.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _ph.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def new_opaque_token() -> str:
    return secrets.token_urlsafe(48)


def obfuscated_account_id(user_id: str) -> str:
    """Stable, non-reversible id passed to Play as obfuscatedAccountId (max 64 chars)."""
    key = get_settings().account_id_hmac_key.encode()
    return hmac.new(key, str(user_id).encode(), hashlib.sha256).hexdigest()


def _fernet() -> Fernet:
    s = get_settings()
    key = s.token_encryption_key
    if not key:  # dev/test only: derive a stable key; production config validation forbids this
        key = base64.urlsafe_b64encode(hashlib.sha256(("dev:" + s.jwt_secret).encode()).digest()).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("cannot decrypt stored token (key changed?)") from exc
