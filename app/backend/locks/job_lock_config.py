"""Job lock backend selection and configuration."""

import math
import os
from pathlib import Path


class JobLockConfig:
    def __init__(
        self,
        backend: str,
        *,
        lock_dir: Path,
        redis_prefix: str = "",
        ttl_seconds: float = 0.0,
    ):
        backend = str(backend).strip().lower() or "file"
        if backend == "memcached":
            raise ValueError(
                "JOB_LOCK_BACKEND=memcached is no longer supported; migrate to Redis "
                "(JOB_LOCK_BACKEND=redis with REDIS_URL and JOB_LOCK_REDIS_PREFIX)."
            )
        if backend not in ("file", "redis"):
            raise ValueError(f"Unknown JOB_LOCK_BACKEND: {backend}")
        self.backend = backend
        self.lock_dir = Path(lock_dir)
        if backend == "redis":
            prefix = str(redis_prefix).strip()
            if not prefix:
                raise ValueError("JOB_LOCK_REDIS_PREFIX is required when JOB_LOCK_BACKEND=redis.")
            ttl = float(ttl_seconds)
            if not math.isfinite(ttl) or ttl <= 0:
                raise ValueError("JOB_LOCK_TTL_SECONDS must be a positive number of seconds.")
            self.redis_prefix = prefix
            self.ttl_seconds = ttl
        else:
            self.redis_prefix = ""
            self.ttl_seconds = 0.0

    @classmethod
    def from_env(cls, default_lock_dir: Path) -> "JobLockConfig":
        backend = os.environ.get("JOB_LOCK_BACKEND", "file").strip().lower() or "file"
        if backend == "file":
            override = os.environ.get("JOB_LOCK_DIR", "").strip()
            lock_dir = Path(override) if override else default_lock_dir
            return cls("file", lock_dir=lock_dir)
        if backend != "redis":
            # Constructor validates memcached migration error and unknown backend names.
            return cls(backend, lock_dir=default_lock_dir)
        prefix = os.environ.get("JOB_LOCK_REDIS_PREFIX", "")
        raw_ttl = os.environ.get("JOB_LOCK_TTL_SECONDS", "").strip()
        if not raw_ttl:
            raise ValueError("JOB_LOCK_TTL_SECONDS is required when JOB_LOCK_BACKEND=redis.")
        try:
            ttl = float(raw_ttl)
        except ValueError:
            raise ValueError("JOB_LOCK_TTL_SECONDS must be a positive number of seconds.") from None
        return cls("redis", lock_dir=default_lock_dir, redis_prefix=prefix, ttl_seconds=ttl)
