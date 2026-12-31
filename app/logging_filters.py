import logging
from urllib.parse import urlsplit


def _normalize_url_path(value) -> str:
    raw = str(value).strip()
    if not raw:
        return ""
    path = urlsplit(raw).path or "/"
    if not path.startswith("/"):
        path = "/" + path
    return path.rstrip("/") or "/"


class AccessLogSkipFilter(logging.Filter):
    """Skip successful uvicorn access logs for configured URL paths."""

    def __init__(self, skip_paths=("/orders/live",)):
        super().__init__()
        normalized = (_normalize_url_path(path) for path in skip_paths)
        self.skip_paths = tuple(path for path in normalized if path)

    def filter(self, record: logging.LogRecord) -> bool:
        if record.name != "uvicorn.access":
            return True
        args = record.args
        if not isinstance(args, tuple) or len(args) < 5:
            return True
        try:
            status_code = int(args[4])
        except (TypeError, ValueError):
            return True
        if status_code >= 400:
            return True
        path = str(args[2]).split("?", 1)[0].rstrip("/") or "/"
        for skip in self.skip_paths:
            if path == skip or path.endswith(skip):
                return False
        return True
