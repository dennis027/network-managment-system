"""Symmetric encryption for secrets at rest (device credentials, MFA seeds).

MultiFernet: the first key in FIELD_ENCRYPTION_KEYS encrypts; every key decrypts, so keys can be
rotated by prepending a new key and running `manage.py rotate_encryption_keys`.
"""
import json
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings


class DecryptionError(Exception):
    pass


@lru_cache(maxsize=1)
def _fernet(keys: tuple) -> MultiFernet:
    return MultiFernet([Fernet(k.encode() if isinstance(k, str) else k) for k in keys])


def fernet() -> MultiFernet:
    return _fernet(tuple(settings.FIELD_ENCRYPTION_KEYS))


def encrypt_str(plaintext: str) -> str:
    return fernet().encrypt(plaintext.encode()).decode()


def decrypt_str(token: str) -> str:
    try:
        return fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:  # wrong key / tampered row
        raise DecryptionError("Unable to decrypt value with configured keys") from exc


def encrypt_json(value) -> str:
    return encrypt_str(json.dumps(value, separators=(",", ":")))


def decrypt_json(token: str):
    return json.loads(decrypt_str(token))


def rotate(token: str) -> str:
    return fernet().rotate(token.encode()).decode()
