"""Application logging: daily rotating files for app and Uvicorn logs."""

import logging
import os
import re
import threading
from datetime import date, timedelta
from pathlib import Path

from .logging_redaction import RedactingFormatter

_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_ATTACHED_LOGGERS = ("", "uvicorn")
_UVICORN_LOGGERS = ("uvicorn",)
_LOG_NAME_RE = re.compile(r"app-(\d{4}-\d{2}-\d{2})\.log")
logging.getLogger("restaurant").addHandler(logging.NullHandler())


class DailyFileHandler(logging.Handler):
    """Write to app-YYYY-MM-DD.log and prune files older than retention days."""

    def __init__(self, log_dir: Path, *, retention_days: int = 15):
        super().__init__()
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.log_dir, 0o700)
        except OSError:
            pass
        self.retention_days = max(1, int(retention_days))
        self._day: date | None = None
        self._stream = None
        self._lock = threading.Lock()
        self.baseFilename = str(self._path_for(date.today()))

    def _path_for(self, day: date) -> Path:
        return self.log_dir / f"app-{day.isoformat()}.log"

    def _cleanup(self, today: date) -> None:
        cutoff = today - timedelta(days=self.retention_days - 1)
        for path in self.log_dir.glob("app-*.log"):
            match = _LOG_NAME_RE.fullmatch(path.name)
            if not match:
                continue
            try:
                day = date.fromisoformat(match.group(1))
            except ValueError:
                continue
            if day < cutoff:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _switch_day(self, today: date) -> None:
        if self._day == today and self._stream is not None:
            return
        if self._stream is not None:
            self._stream.close()
        self._cleanup(today)
        self._day = today
        self.baseFilename = str(self._path_for(today))
        fd = os.open(self.baseFilename, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        os.fchmod(fd, 0o600)
        self._stream = os.fdopen(fd, "a", encoding="utf-8")

    def emit(self, record: logging.LogRecord) -> None:
        try:
            with self._lock:
                self._switch_day(date.today())
                self._stream.write(self.format(record) + "\n")
                self._stream.flush()
        except Exception:
            self.handleError(record)

    def close(self) -> None:
        try:
            if self._stream is not None:
                self._stream.close()
                self._stream = None
        finally:
            super().close()


def _level_env(default: str = "INFO") -> int:
    value = os.environ.get("LOG_LEVEL", default).upper()
    level = getattr(logging, value, None)
    return level if isinstance(level, int) else logging.INFO


def _retention_env(default: int = 15) -> int:
    try:
        value = int(os.environ.get("LOG_RETENTION_DAYS", ""))
        return value if value >= 1 else default
    except ValueError:
        return default


def create_file_handler(
    log_dir: str | Path | None = None,
    *,
    level: int | None = None,
    retention_days: int | None = None,
) -> DailyFileHandler:
    if log_dir is None:
        log_dir = os.environ.get("LOG_DIR", "").strip()
        if not log_dir:
            raise RuntimeError("Missing required environment variable: LOG_DIR")
    directory = Path(log_dir)
    handler = DailyFileHandler(
        directory,
        retention_days=retention_days if retention_days is not None else _retention_env(),
    )
    handler.setLevel(level if level is not None else _level_env())
    handler.setFormatter(RedactingFormatter(_LOG_FORMAT, _DATE_FORMAT))
    return handler


def setup_logging(
    log_dir: str | Path | None = None,
    *,
    level: int | None = None,
    retention_days: int | None = None,
) -> Path:
    """Attach one daily file handler to app and Uvicorn loggers (idempotent)."""
    for name in _ATTACHED_LOGGERS:
        logger = logging.getLogger(name)
        for existing in list(logger.handlers):
            if getattr(existing, "_my_restaurant_log", False):
                logger.removeHandler(existing)
                existing.close()
    handler = create_file_handler(log_dir, level=level, retention_days=retention_days)
    handler._my_restaurant_log = True
    configured_level = level if level is not None else _level_env()
    root = logging.getLogger()
    if root.level == logging.NOTSET or root.level > configured_level:
        root.setLevel(configured_level)
    for name in _ATTACHED_LOGGERS:
        logging.getLogger(name).addHandler(handler)
    for name in _UVICORN_LOGGERS:
        logger = logging.getLogger(name)
        logger.propagate = False
        for existing in list(logger.handlers):
            if type(existing) is logging.StreamHandler:
                logger.removeHandler(existing)
    access = logging.getLogger("uvicorn.access")
    access.disabled = True
    access.propagate = False
    access.setLevel(logging.WARNING)
    for existing in list(access.handlers):
        access.removeHandler(existing)
        existing.close()
    access.addHandler(logging.NullHandler())
    return Path(handler.baseFilename)
