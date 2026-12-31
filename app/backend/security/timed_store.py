import threading
import time


class TimedStore:
    """Thread-safe keyed store with expiry, pruning, and an entry cap."""

    def __init__(self, *, max_entries: int = 10_000, clock=time.monotonic):
        self.max_entries = max_entries
        self._clock = clock
        self._entries: dict[str, tuple[object, float]] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)

    def _prune(self, now: float) -> None:
        for key in [k for k, (_value, expires_at) in self._entries.items() if expires_at <= now]:
            self._entries.pop(key, None)

    def read(self, key: str, fn):
        with self._lock:
            now = self._clock()
            self._prune(now)
            pair = self._entries.get(key)
            return fn(pair[0] if pair is not None else None, now)

    def update(self, key: str, fn):
        """Run fn(current, now) -> (result, value, expires_at) under one lock."""
        with self._lock:
            now = self._clock()
            self._prune(now)
            pair = self._entries.get(key)
            result, value, expires_at = fn(pair[0] if pair is not None else None, now)
            self._entries[key] = (value, expires_at)
            while len(self._entries) > self.max_entries:
                oldest = min(self._entries, key=lambda k: self._entries[k][1])
                self._entries.pop(oldest, None)
            return result

    def delete(self, key: str) -> None:
        with self._lock:
            self._entries.pop(key, None)

    def update_many(self, keys, fn):
        """Run fn(states, now) -> (result, updates) atomically for several keys."""
        with self._lock:
            now = self._clock()
            self._prune(now)
            states = {
                key: (self._entries[key][0] if key in self._entries else None)
                for key in keys
            }
            result, updates = fn(states, now)
            for key, (value, expires_at) in updates.items():
                self._entries[key] = (value, expires_at)
            while len(self._entries) > self.max_entries:
                oldest = min(self._entries, key=lambda k: self._entries[k][1])
                self._entries.pop(oldest, None)
            return result
