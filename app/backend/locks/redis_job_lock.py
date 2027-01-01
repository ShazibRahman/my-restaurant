"""Redis-backed cross-process job lock."""

import logging
import math
import secrets
import threading
from typing import Any

from .job_lock import JobLock

logger = logging.getLogger("restaurant.locks")

_RELEASE_SCRIPT = """
if redis.call('get', KEYS[1]) == ARGV[1] then
    return redis.call('del', KEYS[1])
end
return 0
"""


class RedisJobLock(JobLock):
    def __init__(self, client: Any, *, prefix: str = "my-restaurant:job-lock:", ttl_seconds: float = 300):
        if not prefix.strip():
            raise ValueError("Redis job lock prefix must not be blank.")
        ttl = float(ttl_seconds)
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("Redis job lock TTL must be a positive number of seconds.")
        self.client = client
        self.prefix = prefix
        self.ttl_seconds = ttl
        self._tokens: dict[str, list[str]] = {}
        self._mutex = threading.Lock()

    def acquire(self, name: str) -> bool:
        key = f"{self.prefix}{name}"
        token = secrets.token_hex(16)
        ttl_ms = max(1, int(math.ceil(self.ttl_seconds * 1000)))
        try:
            acquired = self.client.set(key, token, nx=True, px=ttl_ms)
        except Exception as exc:
            logger.warning("job_lock_acquire_failed backend=redis name=%s error=%s", name, type(exc).__name__)
            return False
        if acquired:
            with self._mutex:
                self._tokens.setdefault(name, []).append(token)
            logger.info("job_lock_acquired backend=redis name=%s", name)
            return True
        logger.info("job_lock_busy backend=redis name=%s", name)
        return False

    def release(self, name: str) -> None:
        with self._mutex:
            tokens = self._tokens.get(name)
            token = tokens.pop(0) if tokens else None
            if tokens == []:
                self._tokens.pop(name, None)
        if token is None:
            return
        key = f"{self.prefix}{name}"
        try:
            released = self.client.eval(_RELEASE_SCRIPT, 1, key, token)
            if released:
                logger.info("job_lock_released backend=redis name=%s", name)
            else:
                logger.info("job_lock_release_skipped backend=redis name=%s", name)
        except Exception as exc:
            logger.warning("job_lock_release_failed backend=redis name=%s error=%s", name, type(exc).__name__)
