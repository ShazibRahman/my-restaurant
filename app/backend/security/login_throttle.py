import math
import threading
import time


class LoginThrottle:
    """In-memory failed-login limiter per IP+username (single-process app)."""

    def __init__(self, *, max_attempts: int = 5, window_seconds: int = 600,
                 lock_seconds: int = 300, max_entries: int = 10_000, clock=time.monotonic):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.lock_seconds = lock_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._states: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        expired = [
            key for key, state in self._states.items()
            if state["locked_until"] <= now and now >= state["window_start"] + self.window_seconds
        ]
        for key in expired:
            self._states.pop(key, None)

    def _evict_oldest(self) -> None:
        oldest = min(self._states, key=lambda key: self._states[key]["window_start"])
        self._states.pop(oldest, None)

    def locked_for(self, key: str) -> int:
        now = self._clock()
        with self._lock:
            self._prune(now)
            state = self._states.get(key)
            if state is None:
                return 0
            if state["locked_until"] > now:
                return max(1, int(math.ceil(state["locked_until"] - now)))
            return 0

    def record_failure(self, key: str) -> None:
        now = self._clock()
        with self._lock:
            self._prune(now)
            state = self._states.get(key)
            if state is None or now >= state["window_start"] + self.window_seconds:
                state = {"attempts": 0, "window_start": now, "locked_until": 0}
            state["attempts"] += 1
            if state["attempts"] >= self.max_attempts:
                state["locked_until"] = now + self.lock_seconds
                state["attempts"] = 0
                state["window_start"] = now
            self._states[key] = state
            while len(self._states) > self.max_entries:
                self._evict_oldest()

    def record_success(self, key: str) -> None:
        with self._lock:
            self._states.pop(key, None)
