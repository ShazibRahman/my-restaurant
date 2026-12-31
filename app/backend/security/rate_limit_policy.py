from dataclasses import dataclass


@dataclass(frozen=True)
class RateLimitPolicy:
    name: str
    limit: int
    window_seconds: int

    def __post_init__(self):
        if not self.name:
            raise ValueError("RateLimitPolicy name is required")
        if self.limit < 1:
            raise ValueError("RateLimitPolicy limit must be positive")
        if self.window_seconds < 1:
            raise ValueError("RateLimitPolicy window_seconds must be positive")
