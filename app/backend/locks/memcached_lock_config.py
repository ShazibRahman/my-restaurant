from pathlib import Path

from ..config.memcached import MemcachedConfig
from .memcached_job_lock import MemcachedJobLock


class MemcachedLockConfig:
    @classmethod
    def from_env(cls, _lock_dir: Path) -> MemcachedJobLock:
        memcached: MemcachedConfig = MemcachedConfig.from_env()
        return MemcachedJobLock(
            memcached.client(), prefix=memcached.prefix, ttl_seconds=memcached.ttl_seconds
        )
