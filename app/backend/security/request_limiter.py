import time

from .memory_fixed_window_store import MemoryFixedWindowStore


class RequestLimiter:
    """Fixed-window request limiter per client key."""

    def __init__(
        self,
        *,
        limit: int = 240,
        write_limit: int = 60,
        window_seconds: int = 60,
        clock=time.monotonic,
        store=None,
    ):
        self.limit = limit
        self.write_limit = write_limit
        self.window_seconds = window_seconds
        self._store = store if store is not None else MemoryFixedWindowStore(
            max_entries=10_000, clock=clock
        )

    def check(self, key: str, *, is_write: bool = False) -> int:
        """Record one request; returns 0 when allowed or retry-after seconds when limited."""
        bucket = f"{key}:{'w' if is_write else 'r'}"
        limit = self.write_limit if is_write else self.limit
        return self._store.consume_many([(bucket, limit, self.window_seconds)])
