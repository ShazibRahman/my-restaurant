"""Redis-backed 404-burst blocker preserving sliding-window semantics."""

import math

from redis.exceptions import RedisError

from ..exceptions import RateLimitUnavailableError
from .positive_int import positive_int
from .redis_key_hasher import RedisKeyHasher

_MARGIN_MS = 2000

_BLOCKED_FOR_SCRIPT = """
local raw = redis.call('HGET', KEYS[1], 'blocked_until')
if raw == false then
    return 0
end
local blocked_until = tonumber(raw)
if not blocked_until then
    return redis.error_reply('ERR invalid bot-block state')
end
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
if blocked_until <= now then
    return 0
end
local retry = math.ceil((blocked_until - now) / 1000000)
if retry < 1 then retry = 1 end
return retry
"""

_RECORD_404_SCRIPT = """
local threshold = tonumber(ARGV[1])
local window_us = tonumber(ARGV[2]) * 1000000
local ban_us = tonumber(ARGV[3]) * 1000000
local potential = tonumber(ARGV[4])
if not threshold or threshold < 1 or math.floor(threshold) ~= threshold
    or not window_us or window_us < 1 or not ban_us or ban_us < 1 then
    return redis.error_reply('ERR invalid bot-block arguments')
end
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local raw_times, raw_blocked = unpack(redis.call('HMGET', KEYS[1], 'times', 'blocked_until'))
local blocked_until = 0
if raw_blocked ~= false then
    blocked_until = tonumber(raw_blocked)
    if not blocked_until then
        return redis.error_reply('ERR invalid bot-block state')
    end
end
if blocked_until > now then
    local retry = math.ceil((blocked_until - now) / 1000000)
    if retry < 1 then retry = 1 end
    return retry
end
local times_raw = raw_times
if blocked_until > 0 and blocked_until <= now then
    times_raw = false
end
local kept = {}
local cutoff = now - window_us
if times_raw ~= false then
    for token in string.gmatch(times_raw, '[^,]+') do
        local stamp = tonumber(token)
        if not stamp then
            return redis.error_reply('ERR invalid bot-block state')
        end
        if stamp > cutoff then
            kept[#kept + 1] = stamp
        end
    end
end
kept[#kept + 1] = now
local result = 0
if #kept >= threshold then
    blocked_until = now + ban_us
    result = potential
else
    blocked_until = 0
end
local chunks = {}
for i = 1, #kept do
    chunks[i] = string.format('%.0f', kept[i])
end
local times_value = table.concat(chunks, ',')
local expires_at = math.max(now + window_us, blocked_until)
local ttl_ms = math.ceil((expires_at - now) / 1000) + __MARGIN_MS__
if ttl_ms < 1 then ttl_ms = 1 end
redis.call('HSET', KEYS[1], 'times', times_value, 'blocked_until', string.format('%.0f', blocked_until))
redis.call('PEXPIRE', KEYS[1], ttl_ms)
return result
""".replace("__MARGIN_MS__", str(_MARGIN_MS))


class RedisBotBlocker:
    """Redis sliding-window bot blocker. max_entries is memory-only; Redis relies on TTL + maxmemory."""

    def __init__(
        self,
        client,
        hasher: RedisKeyHasher,
        *,
        namespace: str,
        threshold: int = 15,
        window_seconds: int = 300,
        ban_seconds: int = 3600,
        max_entries: int = 10_000,
    ):
        if not namespace.strip():
            raise ValueError("Bot-block namespace must not be blank.")
        self.client = client
        self.hasher = hasher
        self.namespace = namespace
        self.threshold = positive_int("threshold", threshold)
        self.window_seconds = positive_int("window_seconds", window_seconds)
        self.ban_seconds = positive_int("ban_seconds", ban_seconds)
        self.max_entries = positive_int("max_entries", max_entries)

    def _key(self, client_ip: str) -> str:
        return self.hasher.key(self.namespace, client_ip)

    def blocked_for(self, client_ip: str, now: float | None = None) -> int:
        try:
            result = self.client.eval(_BLOCKED_FOR_SCRIPT, 1, self._key(client_ip))
        except RedisError:
            raise RateLimitUnavailableError("Bot-block storage unavailable.") from None
        return int(result)

    def record_404(self, client_ip: str, path: str = "", now: float | None = None) -> int:
        try:
            result = self.client.eval(
                _RECORD_404_SCRIPT,
                1,
                self._key(client_ip),
                str(self.threshold),
                str(self.window_seconds),
                str(self.ban_seconds),
                str(self.ban_seconds),
            )
        except RedisError:
            raise RateLimitUnavailableError("Bot-block storage unavailable.") from None
        return int(result)
