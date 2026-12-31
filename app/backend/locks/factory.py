import logging
from pathlib import Path

from .file_job_lock import FileJobLock
from .job_lock import JobLock
from .job_lock_config import JobLockConfig
from .redis_job_lock import RedisJobLock

logger = logging.getLogger("restaurant.locks")


def build_job_lock(config: JobLockConfig, *, redis_client=None) -> JobLock:
    if config.backend == "file":
        logger.info("job_lock_backend backend=file")
        return FileJobLock(config.lock_dir)
    if redis_client is None:
        raise ValueError("A shared Redis client is required for the Redis job lock backend.")
    logger.info("job_lock_backend backend=redis")
    return RedisJobLock(redis_client, prefix=config.redis_prefix, ttl_seconds=config.ttl_seconds)


def build_job_lock_from_env(lock_dir: Path, *, redis_client=None) -> JobLock:
    config = JobLockConfig.from_env(lock_dir)
    return build_job_lock(config, redis_client=redis_client)
