"""Redis Lua fixed-window store for atomic multi-policy consumption."""

from redis.exceptions import RedisError

from ..exceptions import RateLimitUnavailableError
from .fixed_window_rules import prepare_fixed_window_rules
from .positive_int import positive_int
from .redis_key_hasher import RedisKeyHasher

_MARGIN_MS = 2000

_FIXED_WINDOW_SCRIPT = """
local n = #KEYS
if n == 0 or #ARGV ~= n * 2 then
    return redis.error_reply('ERR invalid rate-limit script arguments')
end
local limits = {}
local windows = {}
for i = 1, n do
    local limit = tonumber(ARGV[(i - 1) * 2 + 1])
    local window = tonumber(ARGV[(i - 1) * 2 + 2])
    if not limit or limit < 1 or math.floor(limit) ~= limit then
        return redis.error_reply('ERR invalid rate-limit limit')
    end
    if not window or window < 1 or math.floor(window) ~= window then
        return redis.error_reply('ERR invalid rate-limit window')
    end
    limits[i] = limit
    windows[i] = window * 1000000
end
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])
local states = {}
local pending = {}
local max_retry = 0
for i = 1, n do
    local values = redis.call('HMGET', KEYS[i], 's', 'c')
    local start_raw = values[1]
    local count_raw = values[2]
    local missing = (start_raw == false and count_raw == false)
    if not missing and (start_raw == false or count_raw == false) then
        return redis.error_reply('ERR invalid rate-limit state')
    end
    local state = nil
    if not missing then
        local start = tonumber(start_raw)
        local count = tonumber(count_raw)
        if not start or not count or count < 0 or math.floor(count) ~= count then
            return redis.error_reply('ERR invalid rate-limit state')
        end
        state = { start = start, count = count }
    end
    if state == nil or now - state.start >= windows[i] then
        pending[i] = { start = now, count = 1 }
    elseif state.count >= limits[i] then
        local retry = math.ceil((windows[i] - (now - state.start)) / 1000000)
        if retry < 1 then retry = 1 end
        if retry > max_retry then max_retry = retry end
    else
        pending[i] = { start = state.start, count = state.count + 1 }
    end
    states[i] = state
end
if max_retry > 0 then
    return {0, max_retry}
end
for i = 1, n do
    local item = pending[i]
    redis.call('HSET', KEYS[i], 's', item.start, 'c', item.count)
    local remaining_us = windows[i] - (now - item.start)
    local ttl_ms = math.ceil(remaining_us / 1000) + %d
    if ttl_ms < 1 then ttl_ms = 1 end
    redis.call('PEXPIRE', KEYS[i], ttl_ms)
end
return {1, 0}
""" % _MARGIN_MS


class RedisFixedWindowStore:
    """Lua fixed-window store. Redis memory is bounded by TTL + server maxmemory; max_entries is kept for parity only."""

    def __init__(
        self,
        client,
        hasher: RedisKeyHasher,
        *,
        namespace: str,
        max_entries: int = 10_000,
    ):
        if not namespace.strip():
            raise ValueError("Redis fixed-window namespace must not be blank.")
        self.client = client
        self.hasher = hasher
        self.namespace = namespace
        self.max_entries = positive_int("max_entries", max_entries)

    def consume_many(self, rules) -> int:
        prepared = prepare_fixed_window_rules(rules)
        if not prepared:
            return 0
        keys = [self.hasher.key(self.namespace, key) for key, _limit, _window in prepared]
        args = []
        for _key, limit, window in prepared:
            args.extend((str(limit), str(window)))
        try:
            result = self.client.eval(_FIXED_WINDOW_SCRIPT, len(keys), *keys, *args)
        except RedisError:
            raise RateLimitUnavailableError("Rate-limit storage unavailable.") from None
        if not isinstance(result, (list, tuple)) or len(result) != 2:
            raise RateLimitUnavailableError("Rate-limit storage returned an invalid response.")
        allowed, retry = int(result[0]), int(result[1])
        if allowed not in (0, 1):
            raise RateLimitUnavailableError("Rate-limit storage returned an invalid response.")
        return 0 if allowed else max(1, retry)
