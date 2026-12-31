import math
import time

from .rate_limit_policy import RateLimitPolicy
from .timed_store import TimedStore


class RateLimiter:
    """Atomic in-memory multi-policy fixed-window limiter keyed by trusted identities."""

    def __init__(self, *, max_entries: int = 10_000, clock=time.monotonic):
        self._store = TimedStore(max_entries=max_entries, clock=clock)

    def __len__(self) -> int:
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
            prepared.append((policy, key))
        if not prepared:
            return 0

        def step(states, now):
            pending = {}
            retries = []
            for policy, key in prepared:
                state = states[key]
                if state is None or now - state["start"] >= policy.window_seconds:
                    pending[key] = (
                        {"start": now, "count": 1},
                        now + policy.window_seconds,
                    )
                elif state["count"] >= policy.limit:
                    retries.append(
                        max(1, int(math.ceil(policy.window_seconds - (now - state["start"]))))
                    )
                else:
                    pending[key] = (
                        {"start": state["start"], "count": state["count"] + 1},
                        state["start"] + policy.window_seconds,
                    )
            if retries:
                return max(retries), {}
            return 0, pending

        return self._store.update_many([key for _policy, key in prepared], step)
