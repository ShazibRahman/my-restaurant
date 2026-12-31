"""Redis Lua failed-login throttle store."""

from redis.exceptions import RedisError

from ..exceptions import RateLimitUnavailableError
from .positive_int import positive_int
from .redis_key_hasher import RedisKeyHasher

_MARGIN_MS = 2000

_LOCKED_FOR_SCRIPT = """
local value = redis.call('HGET', KEYS[1], 'l')
if value == false then
    return 0
end
local locked_until = tonumber(value)
if not locked_until then
    return redis.error_reply('ERR invalid login-throttle state')
end
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
if locked_until <= now then
    return 0
end
local retry = math.ceil((locked_until - now) / 1000000)
if retry < 1 then retry = 1 end
return retry
"""

_RECORD_FAILURE_SCRIPT = """
local max_attempts = tonumber(ARGV[1])
local window_us = tonumber(ARGV[2]) * 1000000
local lock_us = tonumber(ARGV[3]) * 1000000
if not max_attempts or max_attempts < 1 or math.floor(max_attempts) ~= max_attempts then
    return redis.error_reply('ERR invalid login-throttle arguments')
end
if not window_us or window_us < 1 or not lock_us or lock_us < 1 then
    return redis.error_reply('ERR invalid login-throttle arguments')
end
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local values = redis.call('HMGET', KEYS[1], 'a', 'w', 'l')
local attempts = values[1]
local window_start = values[2]
local locked_until = values[3]
if attempts == false and window_start == false and locked_until == false then
    attempts, window_start, locked_until = 0, now, 0
else
    attempts = tonumber(attempts)
    window_start = tonumber(window_start)
    locked_until = tonumber(locked_until)
    if not attempts or not window_start or not locked_until
        or attempts < 0 or math.floor(attempts) ~= attempts then
        return redis.error_reply('ERR invalid login-throttle state')
    end
end
if now >= window_start + window_us then
    attempts = 0
    window_start = now
    locked_until = 0
end
attempts = attempts + 1
if attempts >= max_attempts then
    locked_until = now + lock_us
    attempts = 0
    window_start = now
end
local expires_at = math.max(locked_until, window_start + window_us)
local ttl_ms = math.ceil((expires_at - now) / 1000) + %d
if ttl_ms < 1 then ttl_ms = 1 end
redis.call('HSET', KEYS[1], 'a', attempts, 'w', window_start, 'l', locked_until)
redis.call('PEXPIRE', KEYS[1], ttl_ms)
return 1
""" % _MARGIN_MS


class RedisLoginThrottleStore:
    def __init__(
        self,
        client,
        hasher: RedisKeyHasher,
        *,
        namespace: str,
        max_attempts: int = 5,
        window_seconds: int = 600,
        lock_seconds: int = 300,
    ):
        if not namespace.strip():
            raise ValueError("Login throttle namespace must not be blank.")
        self.client = client
        self.hasher = hasher
        self.namespace = namespace
        self.max_attempts = positive_int("max_attempts", max_attempts)
        self.window_seconds = positive_int("window_seconds", window_seconds)
        self.lock_seconds = positive_int("lock_seconds", lock_seconds)

    def locked_for(self, key: str) -> int:
        try:
            result = self.client.eval(
                _LOCKED_FOR_SCRIPT, 1, self.hasher.key(self.namespace, key)
            )
        except RedisError:
            raise RateLimitUnavailableError("Login throttle storage unavailable.") from None
        return int(result)

    def record_failure(self, key: str) -> None:
        try:
            self.client.eval(
                _RECORD_FAILURE_SCRIPT,
                1,
                self.hasher.key(self.namespace, key),
                str(self.max_attempts),
                str(self.window_seconds),
                str(self.lock_seconds),
            )
        except RedisError:
            raise RateLimitUnavailableError("Login throttle storage unavailable.") from None

    def record_success(self, key: str) -> None:
        try:
            self.client.delete(self.hasher.key(self.namespace, key))
        except RedisError:
            raise RateLimitUnavailableError("Login throttle storage unavailable.") from None
