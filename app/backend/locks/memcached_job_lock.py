import logging
import math
import secrets
import threading

from ..config.memcached_client import MemcachedClientType
from .job_lock import JobLock

logger = logging.getLogger("restaurant.locks")


class MemcachedJobLock(JobLock):
    def __init__(self, client: MemcachedClientType, *, prefix: str = "my-restaurant:lock:", ttl_seconds: float = 300):
        self.client: MemcachedClientType = client
        self.prefix: str = prefix
        self.ttl_seconds: float = float(ttl_seconds)
        self._tokens: dict[str, bytes] = {}
        self._mutex: threading.Lock = threading.Lock()

    def acquire(self, name: str) -> bool:
        key: str = f"{self.prefix}{name}"
        token: bytes = secrets.token_hex(16).encode("ascii")
        try:
            added: bool = self.client.add(
                key, token, expire=int(math.ceil(self.ttl_seconds)), noreply=False
            )
        except Exception as exc:
            logger.warning("job_lock_acquire_failed backend=memcached name=%s error=%s", name, exc)
            return False
        if added:
            with self._mutex:
                self._tokens[name] = token
            logger.info("job_lock_acquired backend=memcached name=%s", name)
            return True
        logger.info("job_lock_busy backend=memcached name=%s", name)
        return False

    def release(self, name: str) -> None:
        with self._mutex:
            token: bytes | None = self._tokens.pop(name, None)
        if token is None:
            return
        key: str = f"{self.prefix}{name}"
        try:
            if self.client.get(key) == token:
                self.client.delete(key)
                logger.info("job_lock_released backend=memcached name=%s", name)
        except Exception as exc:
            logger.warning("job_lock_release_failed backend=memcached name=%s error=%s", name, exc)
