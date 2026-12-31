"""Memory fixed-window store used by RateLimiter and RequestLimiter."""

import math
import time

from .fixed_window_rules import prepare_fixed_window_rules
from .positive_int import positive_int
from .timed_store import TimedStore


class MemoryFixedWindowStore:
    def __init__(self, *, max_entries: int = 10_000, clock=time.monotonic):
        self._store = TimedStore(max_entries=positive_int("max_entries", max_entries), clock=clock)

    def __len__(self) -> int:
        return len(self._store)

    def consume_many(self, rules) -> int:
        prepared = prepare_fixed_window_rules(rules)
        if not prepared:
            return 0

        def step(states, now):
            pending = {}
            retries = []
            for key, limit, window in prepared:
                state = states[key]
                if state is None or now - state["start"] >= window:
                    pending[key] = (
                        {"start": now, "count": 1},
                        now + window,
                    )
                elif state["count"] >= limit:
                    retries.append(max(1, int(math.ceil(window - (now - state["start"])))))
                else:
                    pending[key] = (
                        {"start": state["start"], "count": state["count"] + 1},
                        state["start"] + window,
                    )
            if retries:
                return max(retries), {}
            return 0, pending

        return self._store.update_many([key for key, _limit, _window in prepared], step)
