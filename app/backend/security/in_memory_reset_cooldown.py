import math
import time

from .timed_store import TimedStore


class InMemoryResetCooldown:
    """In-memory short cooldown for repeated password-reset requests."""

    def __init__(self, *, ttl_seconds: float = 120, max_entries: int = 10_000, clock=time.monotonic):
        self.ttl_seconds = ttl_seconds
        self._store = TimedStore(max_entries=max_entries, clock=clock)

    def _remaining(self, until, now):
        if until is None or until <= now:
            return 0
        return max(1, int(math.ceil(until - now)))

    def remaining(self, key: str) -> int:
        return self._store.read(key, self._remaining)

    def try_start(self, key: str) -> int:
        def step(until, now):
            current = self._remaining(until, now)
            if current:
                return current, until, until
            until = now + self.ttl_seconds
            return 0, until, until

        return self._store.update(key, step)

    def clear(self, key: str) -> None:
        self._store.delete(key)
