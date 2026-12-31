"""Rate-limit storage backend selection."""

import os


class RateLimitBackendConfig:
    def __init__(self, backend: str = "memory", *, redis_prefix: str = ""):
        backend = backend.strip().lower() or "memory"
        if backend not in ("memory", "redis"):
            raise ValueError(f"Unknown RATE_LIMIT_BACKEND: {backend}")
        if backend == "redis" and not redis_prefix.strip():
            raise ValueError("RATE_LIMIT_REDIS_PREFIX is required when RATE_LIMIT_BACKEND=redis.")
        self.backend = backend
        self.redis_prefix = redis_prefix.strip() if backend == "redis" else ""

    @classmethod
    def from_env(cls) -> "RateLimitBackendConfig":
        backend = os.environ.get("RATE_LIMIT_BACKEND", "memory").strip().lower() or "memory"
        prefix = os.environ.get("RATE_LIMIT_REDIS_PREFIX", "")
        return cls(backend, redis_prefix=prefix)
