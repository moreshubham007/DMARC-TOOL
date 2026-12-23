"""Reversible encryption for secrets we must use again: customers' mailbox passwords and
OAuth tokens. Everything else secret is hashed (passwords, tokens) and never decrypted.

Fernet (AES-128-CBC + HMAC-SHA256) from `cryptography`, keyed by MAILBOX_ENCRYPTION_KEYS.
MultiFernet encrypts with the first key and decrypts with any, so keys can be rotated
without downtime: put the new key first, then run `python -m app.cli rotate-mailbox-keys`.
"""

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import Settings, fernet_keys, get_settings
from app.services.errors import UnavailableError


class DecryptionError(Exception):
    """The stored value was made with a key that is no longer configured, or altered."""


def _box(settings: Settings | None) -> MultiFernet:
    keys = fernet_keys((settings or get_settings()).mailbox_encryption_keys.get_secret_value())
    if not keys:
        raise UnavailableError(
            "Connecting mailboxes is not set up on this server (MAILBOX_ENCRYPTION_KEYS)."
        )
    return MultiFernet([Fernet(key) for key in keys])


def encrypt(plaintext: str, settings: Settings | None = None) -> bytes:
    return _box(settings).encrypt(plaintext.encode("utf-8"))


def decrypt(token: bytes, settings: Settings | None = None, *, ttl: int | None = None) -> str:
    """`ttl`: refuse values encrypted more than this many seconds ago."""
    try:
        return _box(settings).decrypt(token, ttl=ttl).decode("utf-8")
    except InvalidToken as exc:
        raise DecryptionError("stored secret cannot be decrypted with the configured keys") from exc


def rotate(token: bytes, settings: Settings | None = None) -> bytes:
    """Re-encrypt with the first key (no-op in meaning; the ciphertext changes)."""
    try:
        return _box(settings).rotate(token)
    except InvalidToken as exc:
        raise DecryptionError("stored secret cannot be decrypted with the configured keys") from exc
