"""Password hashing, opaque tokens and CSRF tokens.

- Passwords: Argon2id (argon2-cffi defaults = RFC 9106 low-memory profile).
- Session / email / invitation tokens: 256-bit random, URL-safe. Only SHA-256 hashes
  are stored, so a database leak does not yield usable tokens.
- CSRF token: HMAC(APP_SECRET_KEY, session token hash) - bound to the session,
  not stored, verified in constant time.
"""

import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.core.config import get_settings

_hasher = PasswordHasher()  # argon2id

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 128  # bounds hashing cost (DoS)

# Verified against when the user does not exist, so login timing does not reveal
# whether an account exists.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    return _hasher.check_needs_rehash(password_hash)


def new_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def csrf_token_for(session_token_hash: str) -> str:
    key = get_settings().app_secret_key.get_secret_value().encode("utf-8")
    return hmac.new(key, b"csrf:" + session_token_hash.encode("ascii"), hashlib.sha256).hexdigest()


def csrf_token_valid(session_token_hash: str, presented: str | None) -> bool:
    if not presented:
        return False
    return hmac.compare_digest(csrf_token_for(session_token_hash), presented)
