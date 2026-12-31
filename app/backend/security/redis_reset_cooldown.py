"""Redis-backed atomic cooldown for password-reset and account-email limits."""

import math

from redis.exceptions import RedisError

from ..exceptions import RateLimitUnavailableError
from .redis_key_hasher import RedisKeyHasher

_MARGIN_MS = 2000

_TRY_START_SCRIPT = """
local ttl_us = tonumber(ARGV[1])
local margin_ms = tonumber(ARGV[2])
if not ttl_us or ttl_us < 1 or not margin_ms or margin_ms < 0 then
    return redis.error_reply('ERR invalid cooldown arguments')
end
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local raw = redis.call('GET', KEYS[1])
if raw ~= false then
    local until_us = tonumber(raw)
    if not until_us then
        return redis.error_reply('ERR invalid cooldown state')
    end
    if until_us > now then
        local retry = math.ceil((until_us - now) / 1000000)
        if retry < 1 then retry = 1 end
        return retry
    end
end
local until_us = now + ttl_us
local ttl_ms = math.ceil(ttl_us / 1000) + margin_ms
redis.call('SET', KEYS[1], string.format('%.0f', until_us), 'PX', ttl_ms)
return 0
"""

_REMAINING_SCRIPT = """
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local raw = redis.call('GET', KEYS[1])
if raw == false then
    return 0
end
local until_us = tonumber(raw)
if not until_us then
    return redis.error_reply('ERR invalid cooldown state')
end
if until_us <= now then
    return 0
end
local retry = math.ceil((until_us - now) / 1000000)
if retry < 1 then retry = 1 end
return retry
"""


class RedisResetCooldown:
    def __init__(
        self,
        client,
        hasher: RedisKeyHasher,
        *,
        namespace: str,
        ttl_seconds: float = 120,
    ):
        ttl = float(ttl_seconds)
        if not math.isfinite(ttl) or ttl <= 0:
            raise ValueError("Cooldown TTL must be a positive number of seconds.")
        if not namespace.strip():
            raise ValueError("Cooldown namespace must not be blank.")
        self.client = client
        self.hasher = hasher
        self.namespace = namespace
        self.ttl_seconds = ttl
        self._ttl_us = max(1, int(math.ceil(ttl * 1_000_000)))

    def _key(self, key: str) -> str:
        return self.hasher.key(self.namespace, key)

    def try_start(self, key: str) -> int:
        try:
            result = self.client.eval(
                _TRY_START_SCRIPT, 1, self._key(key), str(self._ttl_us), str(_MARGIN_MS)
            )
        except RedisError:
            raise RateLimitUnavailableError("Cooldown storage unavailable.") from None
        return int(result)

    def remaining(self, key: str) -> int:
        try:
            result = self.client.eval(_REMAINING_SCRIPT, 1, self._key(key))
        except RedisError:
            raise RateLimitUnavailableError("Cooldown storage unavailable.") from None
        return int(result)

    def clear(self, key: str) -> None:
        try:
            self.client.delete(self._key(key))
        except RedisError:
            raise RateLimitUnavailableError("Cooldown storage unavailable.") from None
