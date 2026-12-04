"""Fixed-window rate limiting for authentication endpoints (plan §14).

Keys are SHA-256 hashed so email addresses and IPs are not stored in Redis in clear.
If Redis is unavailable the limiter fails OPEN (logs a warning): an outage of the
limiter must not lock every user out. Password hashing cost still applies.
"""

import hashlib
import logging
import time
from collections import defaultdict
from typing import Protocol

import redis

from app.core.config import get_settings
from app.services.errors import RateLimitedError

logger = logging.getLogger(__name__)


class RateLimiter(Protocol):
    def hit(self, scope: str, identifier: str, *, limit: int, window_seconds: int) -> None:
        """Count one attempt; raise RateLimitedError if the limit is exceeded."""
        ...


def _key(scope: str, identifier: str, window_seconds: int) -> str:
    window = int(time.time() // window_seconds)
    digest = hashlib.sha256(identifier.lower().encode("utf-8")).hexdigest()[:32]
    return f"rl:{scope}:{window}:{digest}"


class RedisRateLimiter:
    def __init__(self, client: "redis.Redis") -> None:
        self._client = client

    def hit(self, scope: str, identifier: str, *, limit: int, window_seconds: int) -> None:
        key = _key(scope, identifier, window_seconds)
        try:
            pipe = self._client.pipeline()
            pipe.incr(key)
            pipe.expire(key, window_seconds)
            count = int(pipe.execute()[0])
        except redis.RedisError:
            logger.warning("Rate limiter unavailable; allowing request", extra={"scope": scope})
            return
        if count > limit:
            raise RateLimitedError("Too many attempts. Please wait and try again.")


class InMemoryRateLimiter:
    """For tests and single-process development use."""

    def __init__(self) -> None:
        self._counts: defaultdict[str, int] = defaultdict(int)

    def hit(self, scope: str, identifier: str, *, limit: int, window_seconds: int) -> None:
        key = _key(scope, identifier, window_seconds)
        self._counts[key] += 1
        if self._counts[key] > limit:
            raise RateLimitedError("Too many attempts. Please wait and try again.")


_limiter: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        client = redis.Redis.from_url(
            str(get_settings().redis_url), socket_connect_timeout=1, socket_timeout=1
        )
        _limiter = RedisRateLimiter(client)
    return _limiter
