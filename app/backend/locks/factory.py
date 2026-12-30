import logging
import os
from collections.abc import Callable
from pathlib import Path

from .file_lock_config import FileLockConfig
from .job_lock import JobLock
from .memcached_lock_config import MemcachedLockConfig

logger = logging.getLogger("restaurant.locks")
_CONFIGS: dict[str, Callable[[Path], JobLock]] = {
    "file": FileLockConfig.from_env,
    "memcached": MemcachedLockConfig.from_env,
}


def build_job_lock_from_env(lock_dir: Path) -> JobLock:
    backend: str = os.environ.get("JOB_LOCK_BACKEND", "file").strip().lower() or "file"
    builder: Callable[[Path], JobLock] | None = _CONFIGS.get(backend)
    if builder is None:
        raise ValueError(f"Unknown JOB_LOCK_BACKEND: {backend}")
    logger.info("job_lock_backend backend=%s", backend)
    return builder(lock_dir)
