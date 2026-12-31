import time

from .memory_fixed_window_store import MemoryFixedWindowStore
from .rate_limit_policy import RateLimitPolicy


class RateLimiter:
    """Atomic fixed-window multi-policy limiter keyed by trusted identities."""

    def __init__(self, *, max_entries: int = 10_000, clock=time.monotonic, store=None):
        self._store = store if store is not None else MemoryFixedWindowStore(
            max_entries=max_entries, clock=clock
        )

    def __len__(self) -> int:
        if not hasattr(self._store, "__len__"):
            raise TypeError("Length is only available for the in-memory rate-limit store.")
        return len(self._store)

    def check(self, *rules: tuple[RateLimitPolicy, str]) -> int:
        """Consume every rule together or none; return 0 or max Retry-After seconds."""
        prepared = []
        seen = set()
        for policy, identity in rules:
            key = f"{policy.name}:{identity}"
            if key in seen:
                raise ValueError(f"Duplicate rate-limit bucket: {key}")
            seen.add(key)
            prepared.append((key, policy.limit, policy.window_seconds))
        if not prepared:
            return 0
        return self._store.consume_many(prepared)
