"""Process-wide thread-safe Redis client and connection pool."""

import threading

from redis import Redis

from .redis_client_error import RedisClientConflictError


class RedisClient:
    """Lazy singleton owning one shared Redis connection pool."""

    _client: Redis | None = None
    _url: str | None = None
    _references: int = 0
    _lock: threading.Lock = threading.Lock()

    @classmethod
    def get(
        cls,
        url: str,
        *,
        connect_timeout: float = 1.0,
        timeout: float = 1.0,
    ) -> Redis:
        return cls.acquire(
            url, connect_timeout=connect_timeout, timeout=timeout
        )

    @classmethod
    def acquire(
        cls,
        url: str,
        *,
        connect_timeout: float = 1.0,
        timeout: float = 1.0,
    ) -> Redis:
        with cls._lock:
            if cls._client is None:
                try:
                    cls._client = Redis.from_url(
                        url,
                        decode_responses=True,
                        socket_connect_timeout=connect_timeout,
                        socket_timeout=timeout,
                        max_connections=64,
                    )
                except Exception:
                    raise ValueError("Invalid REDIS_URL configuration.") from None
                cls._url = url
            elif cls._url != url:
                raise RedisClientConflictError("RedisClient already configured with a different REDIS_URL.")
            cls._references += 1
            return cls._client

    @classmethod
    def release(cls) -> None:
        client = None
        with cls._lock:
            if cls._client is None:
                return
            if cls._references > 0:
                cls._references -= 1
            if cls._references > 0:
                return
            client = cls._client
            cls._client = None
            cls._url = None
            cls._references = 0
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    @classmethod
    def reference_count(cls) -> int:
        with cls._lock:
            return cls._references

    @classmethod
    def reset(cls) -> None:
        with cls._lock:
            client = cls._client
            cls._client = None
            cls._url = None
            cls._references = 0
        if client is not None:
            try:
                client.close()
            except Exception:
                pass
