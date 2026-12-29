"""In-memory 404-burst blocker for scanners and bots."""

import math
import threading
import time
from collections import deque


class BotBlocker:
    """Track repeated 404s per client IP and temporarily ban the client."""

    def __init__(self, *, threshold: int = 15, window_seconds: int = 300,
                 ban_seconds: int = 3600, max_entries: int = 10_000, clock=time.monotonic):
        self.threshold = max(1, int(threshold))
        self.window_seconds = max(1, int(window_seconds))
        self.ban_seconds = max(1, int(ban_seconds))
        self.max_entries = max(1, int(max_entries))
        self._clock = clock
        self._states: dict[str, dict] = {}
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        expired = []
        for ip, state in self._states.items():
            state["times"] = deque(t for t in state["times"] if t > cutoff)
            if not state["times"] and state["blocked_until"] <= now:
                expired.append(ip)
        for ip in expired:
            self._states.pop(ip, None)
        while len(self._states) >= self.max_entries:
            oldest_ip = min(
                self._states,
                key=lambda ip: self._states[ip]["times"][-1] if self._states[ip]["times"] else 0,
            )
            self._states.pop(oldest_ip, None)

    def blocked_for(self, client_ip: str, now: float | None = None) -> int:
        now = self._clock() if now is None else now
        with self._lock:
            state = self._states.get(client_ip)
            if state is None or state["blocked_until"] <= now:
                return 0
            return max(1, int(math.ceil(state["blocked_until"] - now)))

    def record_404(self, client_ip: str, path: str = "", now: float | None = None) -> int:
        """Record one 404. Returns ban seconds when this request crosses the threshold."""
        now = self._clock() if now is None else now
        with self._lock:
            self._prune(now)
            state = self._states.get(client_ip)
            if state is None:
                if len(self._states) >= self.max_entries:
                    oldest_ip = min(
                        self._states,
                        key=lambda ip: self._states[ip]["times"][-1] if self._states[ip]["times"] else 0,
                    )
                    self._states.pop(oldest_ip, None)
                state = {"times": deque(), "blocked_until": 0.0}
                self._states[client_ip] = state
            if state["blocked_until"] > now:
                return max(1, int(math.ceil(state["blocked_until"] - now)))
            if state["blocked_until"] and state["blocked_until"] <= now:
                state["times"].clear()
                state["blocked_until"] = 0.0
            cutoff = now - self.window_seconds
            state["times"].append(now)
            state["times"] = deque(t for t in state["times"] if t > cutoff)
            if len(state["times"]) >= self.threshold:
                state["blocked_until"] = now + self.ban_seconds
                return self.ban_seconds
            return 0
