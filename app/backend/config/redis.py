"""Shared Redis connection configuration."""

import os
from urllib.parse import urlsplit


class RedisConfig:
    def __init__(self, url: str):
        if not isinstance(url, str) or not url.strip():
            raise ValueError("REDIS_URL is required when Redis is selected.")
        url = url.strip()
        parsed = urlsplit(url)
        try:
            parsed.port
        except ValueError:
            raise ValueError("REDIS_URL has an invalid port.") from None
        if parsed.scheme not in ("redis", "rediss") or not parsed.hostname:
            raise ValueError("REDIS_URL must be a valid redis:// or rediss:// URL.")
        db_path = parsed.path.rstrip("/")
        if db_path and (not db_path.startswith("/") or not db_path[1:].isdigit()):
            raise ValueError("REDIS_URL must use a numeric database path.")
        self.url = url

    def __repr__(self) -> str:
        return "RedisConfig(url=<redacted>)"

    @classmethod
    def from_env(cls) -> "RedisConfig":
        return cls(os.environ.get("REDIS_URL", ""))
