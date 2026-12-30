import os
from pathlib import Path

from .file_job_lock import FileJobLock


class FileLockConfig:
    @classmethod
    def from_env(cls, lock_dir: Path) -> FileJobLock:
        override: str = os.environ.get("JOB_LOCK_DIR", "").strip()
        return FileJobLock(Path(override) if override else Path(lock_dir))
