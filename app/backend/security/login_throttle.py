import time

from .memory_login_throttle_store import MemoryLoginThrottleStore


class LoginThrottle:
    """Failed-login limiter per IP+username with selectable shared storage."""

    def __init__(
        self,
        *,
        max_attempts: int = 5,
        window_seconds: int = 600,
        lock_seconds: int = 300,
        max_entries: int = 10_000,
        clock=time.monotonic,
        store=None,
    ):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lock_seconds = lock_seconds
        self._store = store if store is not None else MemoryLoginThrottleStore(
            max_attempts=max_attempts,
            window_seconds=window_seconds,
            lock_seconds=lock_seconds,
            max_entries=max_entries,
            clock=clock,
        )

    def locked_for(self, key: str) -> int:
        return self._store.locked_for(key)

    def record_failure(self, key: str) -> None:
        self._store.record_failure(key)

    def record_success(self, key: str) -> None:
        self._store.record_success(key)
