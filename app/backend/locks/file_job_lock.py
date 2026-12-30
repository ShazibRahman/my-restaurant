import fcntl
import logging
import threading
from pathlib import Path
from typing import IO

from .job_lock import JobLock

logger = logging.getLogger("restaurant.locks")


class FileJobLock(JobLock):
    def __init__(self, lock_dir: Path):
        self.lock_dir: Path = Path(lock_dir)
        self._handles: dict[str, IO[str]] = {}
        self._mutex: threading.Lock = threading.Lock()

    def acquire(self, name: str) -> bool:
        with self._mutex:
            if name in self._handles:
                logger.info("job_lock_busy backend=file name=%s", name)
                return False
            self.lock_dir.mkdir(parents=True, exist_ok=True)
            handle: IO[str] = open(self.lock_dir / f"{name}.lock", "a", encoding="utf-8")
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                handle.close()
                logger.info("job_lock_busy backend=file name=%s", name)
                return False
            except BaseException:
                handle.close()
                raise
            self._handles[name] = handle
            logger.info("job_lock_acquired backend=file name=%s", name)
            return True

    def release(self, name: str) -> None:
        with self._mutex:
            handle: IO[str] | None = self._handles.pop(name, None)
        if handle is None:
            return
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
        logger.info("job_lock_released backend=file name=%s", name)
