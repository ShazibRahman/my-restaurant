import math
import threading
import time


class RequestLimiter:
    """In-memory fixed-window request limiter per client key (single-process app)."""

    def __init__(self, *, limit: int = 240, write_limit: int = 60, window_seconds: int = 60,
                 clock=time.monotonic):
        self.limit = limit
        self.write_limit = write_limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._buckets: dict[str, dict] = {}
        self._lock = threading.Lock()

    def check(self, key: str, *, is_write: bool = False) -> int:
        """Record one request; returns 0 when allowed or retry-after seconds when limited."""
        bucket = f"{key}:{'w' if is_write else 'r'}"
        limit = self.write_limit if is_write else self.limit
        now = self._clock()
        with self._lock:
            self._prune(now)
            state = self._buckets.get(bucket)
            if state is None or now - state["start"] >= self.window_seconds:
                self._buckets[bucket] = {"start": now, "count": 1}
                while len(self._buckets) > 10_000:
                    self._evict_oldest()
                return 0
            if state["count"] >= limit:
                return max(1, int(math.ceil(self.window_seconds - (now - state["start"]))))
            state["count"] += 1
            return 0

    def _prune(self, now: float) -> None:
        expired = [k for k, v in self._buckets.items() if now - v["start"] >= self.window_seconds]
        for k in expired:
            self._buckets.pop(k, None)

    def _evict_oldest(self) -> None:
        oldest = min(self._buckets, key=lambda k: self._buckets[k]["start"])
        self._buckets.pop(oldest, None)
