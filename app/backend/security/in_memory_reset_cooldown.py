import math
import threading
import time


class InMemoryResetCooldown:
    """In-memory short cooldown for repeated password-reset requests."""

    def __init__(self, *, ttl_seconds: float = 120, max_entries: int = 10_000, clock=time.monotonic):
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._entries: dict[str, float] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        expired = [key for key, until in self._entries.items() if until <= now]
        for key in expired:
            self._entries.pop(key, None)

    def _remaining_locked(self, key: str, now: float) -> int:
        until = self._entries.get(key)
        if until is None or until <= now:
            return 0
        return max(1, int(math.ceil(until - now)))

    def remaining(self, key: str) -> int:
        now = self._clock()
        with self._lock:
            self._prune(now)
            return self._remaining_locked(key, now)

    def try_start(self, key: str) -> int:
        now = self._clock()
        with self._lock:
            self._prune(now)
            current = self._remaining_locked(key, now)
            if current:
                return current
            self._entries[key] = now + self.ttl_seconds
            while len(self._entries) > self.max_entries:
                oldest = min(self._entries, key=self._entries.get)
                self._entries.pop(oldest, None)
            return 0

    def clear(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)
