"""Memory failed-login throttle store."""

import math
import time

from .positive_int import positive_int
from .timed_store import TimedStore


class MemoryLoginThrottleStore:
    def __init__(
        self,
        *,
        max_attempts: int = 5,
        window_seconds: int = 600,
        lock_seconds: int = 300,
        max_entries: int = 10_000,
        clock=time.monotonic,
    ):
        self.max_attempts = positive_int("max_attempts", max_attempts)
        self.window_seconds = positive_int("window_seconds", window_seconds)
        self.lock_seconds = positive_int("lock_seconds", lock_seconds)
        self._store = TimedStore(max_entries=positive_int("max_entries", max_entries), clock=clock)

    def __len__(self) -> int:
        return len(self._store)

    def locked_for(self, key: str) -> int:
        def read(state, now):
            if state is None or state["locked_until"] <= now:
                return 0
            return max(1, int(math.ceil(state["locked_until"] - now)))

        return self._store.read(key, read)

    def record_failure(self, key: str) -> None:
        def step(state, now):
            if state is None or now >= state["window_start"] + self.window_seconds:
                state = {"attempts": 0, "window_start": now, "locked_until": 0}
            state["attempts"] += 1
            if state["attempts"] >= self.max_attempts:
                state["locked_until"] = now + self.lock_seconds
                state["attempts"] = 0
                state["window_start"] = now
            expires_at = max(
                state["locked_until"], state["window_start"] + self.window_seconds
            )
            return None, state, expires_at

        self._store.update(key, step)

    def record_success(self, key: str) -> None:
        self._store.delete(key)
