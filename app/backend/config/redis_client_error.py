"""Redis client configuration conflict error."""


class RedisClientConflictError(ValueError):
    """Raised when the process Redis client is already configured for another URL."""
