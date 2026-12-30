import math
import os

from .memcached_client import MemcachedClient, MemcachedClientType


def _required_env(name: str) -> str:
    value: str = os.environ.get(name, "").strip()
    if not value:
        raise ValueError(f"{name} is required when JOB_LOCK_BACKEND=memcached.")
    return value


def _positive_seconds(name: str) -> float:
    raw: str = _required_env(name)
    try:
        value: float = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a positive number of seconds.") from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive number of seconds.")
    return value


def _port() -> int:
    raw: str = _required_env("MEMCACHED_PORT")
    try:
        port: int = int(raw)
    except ValueError:
        raise ValueError("MEMCACHED_PORT must be an integer between 1 and 65535.") from None
    if not (1 <= port <= 65535):
        raise ValueError("MEMCACHED_PORT must be an integer between 1 and 65535.")
    return port


class MemcachedConfig:
    host: str
    port: int
    prefix: str
    ttl_seconds: float

    def __init__(self, host: str, port: int, prefix: str, ttl_seconds: float):
        self.host = host
        self.port = port
        self.prefix = prefix
        self.ttl_seconds = ttl_seconds

    @classmethod
    def from_env(cls) -> "MemcachedConfig":
        return cls(
            host=_required_env("MEMCACHED_HOST"),
            port=_port(),
            prefix=_required_env("MEMCACHED_PREFIX"),
            ttl_seconds=_positive_seconds("JOB_LOCK_TTL_SECONDS"),
        )

    def client(self) -> MemcachedClientType:
        return MemcachedClient.get(self.host, self.port, connect_timeout=1.0, timeout=1.0)
