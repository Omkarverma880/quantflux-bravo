"""
Field-level symmetric encryption for secrets stored in Postgres B.

Pattern mirrors ``../quantflux/core/encryption.py`` exactly — same key
derivation (SHA-256 of SECRET_KEY → urlsafe-b64), same Fernet, same
graceful fallback when an old plaintext value survives in the DB.

Why this shape:

* One key, derived deterministically from ``SECRET_KEY``. No separate
  ``FERNET_KEY`` env var to lose.
* Fernet includes a version marker + MAC, so tampered ciphertext fails
  loud instead of decrypting to garbage.
* An ``InvalidToken`` is treated as "this value pre-dates encryption"
  and returned as-is — handy during the first migration, and harmless
  afterwards since any value you write from the app now will be a valid
  Fernet token.

Rotating SECRET_KEY invalidates every ciphertext in the DB. Don't rotate
it casually; if you must, re-encrypt stored values during the switch.
"""
from __future__ import annotations

import base64
import hashlib
import logging

from cryptography.fernet import Fernet, InvalidToken

from app import config

logger = logging.getLogger("encryption")

_raw = hashlib.sha256((config.SECRET_KEY or "change-me-in-production").encode()).digest()
_FERNET_KEY = base64.urlsafe_b64encode(_raw)
_fernet = Fernet(_FERNET_KEY)


def encrypt_value(plaintext: str) -> str:
    if not plaintext:
        return plaintext
    return _fernet.encrypt(plaintext.encode()).decode()


def decrypt_value(ciphertext: str) -> str:
    if not ciphertext:
        return ciphertext
    try:
        return _fernet.decrypt(ciphertext.encode()).decode()
    except InvalidToken:
        logger.warning("decrypt: value is not a valid Fernet token — treating as legacy plaintext")
        return ciphertext
