import logging
import threading

from pymemcache.client.base import Client

logger = logging.getLogger("restaurant.memcached")

MemcachedClientType = Client


class MemcachedClient:
    """Lazy, thread-safe singleton memcached client."""

    _client: Client | None = None
    _lock: threading.Lock = threading.Lock()

    @classmethod
    def get(cls, host: str, port: int, *, connect_timeout: float = 1.0, timeout: float = 1.0) -> MemcachedClientType:
        client: Client | None = cls._client
        if client is not None:
            return client
        with cls._lock:
            if cls._client is None:
                cls._client = Client((host, port), connect_timeout=connect_timeout, timeout=timeout)
                logger.info(
                    "memcached_client_created host=%s port=%s connect_timeout=%.1f timeout=%.1f",
                    host, port, connect_timeout, timeout,
                )
            return cls._client

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            client: Client | None = cls._client
            cls._client = None
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass
