import math
import time

from .timed_store import TimedStore


class RequestLimiter:
    """In-memory fixed-window request limiter per client key (single-process app)."""

    def __init__(self, *, limit: int = 240, write_limit: int = 60, window_seconds: int = 60,
                 clock=time.monotonic):
        self.limit = limit
        self.write_limit = write_limit
        self.window_seconds = window_seconds
        self._store = TimedStore(max_entries=10_000, clock=clock)

    def check(self, key: str, *, is_write: bool = False) -> int:
        """Record one request; returns 0 when allowed or retry-after seconds when limited."""
        bucket = f"{key}:{'w' if is_write else 'r'}"
        limit = self.write_limit if is_write else self.limit

        def step(state, now):
            if state is None or now - state["start"] >= self.window_seconds:
                state = {"start": now, "count": 1}
                return 0, state, now + self.window_seconds
            if state["count"] >= limit:
                retry = max(1, int(math.ceil(self.window_seconds - (now - state["start"]))))
                return retry, state, state["start"] + self.window_seconds
            state["count"] += 1
            return 0, state, state["start"] + self.window_seconds

        return self._store.update(bucket, step)
