from typing import Protocol


class ResetCooldown(Protocol):
    def try_start(self, key: str) -> int:
        """Atomically start the cooldown; return 0 if acquired, else remaining seconds."""
        ...

    def remaining(self, key: str) -> int: ...

    def clear(self, key: str) -> None: ...
