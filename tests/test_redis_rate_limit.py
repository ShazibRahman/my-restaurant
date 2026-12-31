import multiprocessing
import threading
import time
import unittest
from unittest import mock

import redis

from app.backend.exceptions.rate_limit_unavailable_error import RateLimitUnavailableError
from app.backend.security import LoginThrottle, RateLimitPolicy, RateLimiter, RequestLimiter
from app.backend.security.memory_fixed_window_store import MemoryFixedWindowStore
from app.backend.security.redis_bot_blocker import RedisBotBlocker
from app.backend.security.redis_fixed_window_store import RedisFixedWindowStore
from app.backend.security.redis_key_hasher import RedisKeyHasher
from app.backend.security.redis_login_throttle_store import RedisLoginThrottleStore
from app.backend.security.redis_reset_cooldown import RedisResetCooldown
from tests.redis_test_support import LocalRedis


def _consume_in_process(url, prefix, secret, barrier, results):
    client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
    hasher = RedisKeyHasher(prefix, secret)
    store = RedisFixedWindowStore(client, hasher, namespace="v1:process")
    limiter = RateLimiter(store=store)
    session = RateLimitPolicy("process_session", 20, 60)
    table = RateLimitPolicy("process_table", 4, 60)
    barrier.wait(timeout=10)
    results.put(limiter.check((session, "cust:worker"), (table, "table:proc")))
    client.close()


def _login_failure_in_process(url, prefix, secret, barrier, results):
    client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
    hasher = RedisKeyHasher(prefix, secret)
    store = RedisLoginThrottleStore(
        client, hasher, namespace="v1:process-login",
        max_attempts=3, window_seconds=60, lock_seconds=60,
    )
    barrier.wait(timeout=10)
    store.record_failure("ip|user")
    results.put(store.locked_for("ip|user"))
    client.close()


def _cooldown_in_process(url, prefix, secret, barrier, results):
    client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=2, socket_connect_timeout=2)
    hasher = RedisKeyHasher(prefix, secret)
    cooldown = RedisResetCooldown(
        client, hasher, namespace="v1:process-cooldown", ttl_seconds=60
    )
    barrier.wait(timeout=10)
    results.put(cooldown.try_start("same"))
    client.close()


class RedisRateLimitContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalRedis().start()
        cls.client = redis.Redis.from_url(cls.server.url, decode_responses=True)
        cls.secret = b"0123456789abcdef0123456789abcdef"

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.server.stop()

    def setUp(self):
        self.client.flushdb()
        self.hasher = RedisKeyHasher("test:rate-limit:", self.secret)
        self.store = RedisFixedWindowStore(
            self.client, self.hasher, namespace="v1:fixed", max_entries=10_000
        )

    def test_fixed_window_matches_memory_semantics_and_uses_hashed_keys(self):
        limiter = RateLimiter(store=self.store)
        policy = RateLimitPolicy("menu", 2, 60)
        self.assertEqual(limiter.check((policy, "cust:alice-secret-sid")), 0)
        self.assertEqual(limiter.check((policy, "cust:alice-secret-sid")), 0)
        self.assertGreater(limiter.check((policy, "cust:alice-secret-sid")), 0)
        keys = list(self.client.scan_iter(match="*"))
        self.assertTrue(keys)
        self.assertTrue(all("alice-secret-sid" not in key for key in keys))
        self.assertTrue(all(key.startswith("test:rate-limit:v1:fixed:") for key in keys))

    def test_multi_policy_atomic_denial_does_not_consume_session(self):
        limiter = RateLimiter(store=self.store)
        session = RateLimitPolicy("place_session", 2, 60)
        table = RateLimitPolicy("place_table", 1, 30)
        rules = ((session, "cust:a"), (table, "table:1:1"))
        self.assertEqual(limiter.check(*rules), 0)
        self.assertGreater(limiter.check(*rules), 0)
        # window reset table after 30s would allow; use a fresh key to show no session consumed
        store = RedisFixedWindowStore(
            self.client, self.hasher, namespace="v1:fixed-deny", max_entries=10_000
        )
        limiter = RateLimiter(store=store)
        session2 = RateLimitPolicy("s", 2, 3)
        table2 = RateLimitPolicy("t", 1, 1)
        self.assertEqual(limiter.check((session2, "c1"), (table2, "t1")), 0)
        self.assertGreater(limiter.check((session2, "c2"), (table2, "t1")), 0)
        # session c2 was denied without consuming its capacity; use fresh tables.
        time.sleep(1.15)
        self.assertEqual(limiter.check((session2, "c2"), (table2, "t2")), 0)
        self.assertEqual(limiter.check((session2, "c2"), (table2, "t3")), 0)
        self.assertGreater(limiter.check((session2, "c2"), (table2, "t4")), 0)
        # denied by session quota did not consume fresh table t4
        self.assertEqual(limiter.check((session2, "c3"), (table2, "t4")), 0)

    def test_concurrent_customers_share_table_quota(self):
        limiter = RateLimiter(
            store=RedisFixedWindowStore(
                self.client, self.hasher, namespace="v1:concurrent", max_entries=10_000
            )
        )
        session = RateLimitPolicy("session", 50, 60)
        table = RateLimitPolicy("table", 5, 60)
        barrier = threading.Barrier(10)
        results = []
        lock = threading.Lock()

        def worker(index):
            barrier.wait(timeout=5)
            result = limiter.check((session, f"cust:{index}"), (table, "table:7:1"))
            with lock:
                results.append(result)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(sum(1 for result in results if result == 0), 5)
        self.assertEqual(sum(1 for result in results if result > 0), 5)

    def test_retry_after_uses_redis_time_and_expires(self):
        limiter = RequestLimiter(
            limit=1, write_limit=1, window_seconds=1,
            store=RedisFixedWindowStore(
                self.client, self.hasher, namespace="v1:short", max_entries=100
            ),
        )
        self.assertEqual(limiter.check("ip"), 0)
        retry = limiter.check("ip")
        self.assertIn(retry, (1,))
        time.sleep(1.1)
        self.assertEqual(limiter.check("ip"), 0)

    def test_login_throttle_lockout_and_success_clear(self):
        store = RedisLoginThrottleStore(
            self.client, self.hasher, namespace="v1:login",
            max_attempts=2, window_seconds=60, lock_seconds=30,
        )
        throttle = LoginThrottle(max_attempts=2, window_seconds=60, lock_seconds=30, store=store)
        self.assertEqual(throttle.locked_for("ip|user"), 0)
        throttle.record_failure("ip|user")
        self.assertEqual(throttle.locked_for("ip|user"), 0)
        throttle.record_failure("ip|user")
        self.assertGreater(throttle.locked_for("ip|user"), 0)
        self.assertGreater(throttle.locked_for("ip|user"), 0)
        throttle.record_success("ip|user")
        self.assertEqual(throttle.locked_for("ip|user"), 0)
        self.assertTrue(all("ip|user" not in key for key in self.client.scan_iter(match="*")))

    def test_cooldown_atomic_start_remaining_clear_and_expiry(self):
        cooldown = RedisResetCooldown(
            self.client, self.hasher, namespace="v1:cooldown",
            ttl_seconds=0.5,
        )
        self.assertEqual(cooldown.remaining("testclient|owner@example.com"), 0)
        self.assertEqual(cooldown.try_start("testclient|owner@example.com"), 0)
        self.assertGreater(cooldown.try_start("testclient|owner@example.com"), 0)
        self.assertGreater(cooldown.remaining("testclient|owner@example.com"), 0)
        cooldown.clear("testclient|owner@example.com")
        self.assertEqual(cooldown.remaining("testclient|owner@example.com"), 0)
        self.assertEqual(cooldown.try_start("testclient|owner@example.com"), 0)
        time.sleep(0.65)
        self.assertEqual(cooldown.remaining("testclient|owner@example.com"), 0)

    def test_cooldown_concurrent_try_start_has_one_winner(self):
        cooldown = RedisResetCooldown(
            self.client, self.hasher, namespace="v1:cooldown-concurrent",
            ttl_seconds=60,
        )
        barrier = threading.Barrier(8)
        results = []
        lock = threading.Lock()

        def worker():
            barrier.wait(timeout=5)
            result = cooldown.try_start("same")
            with lock:
                results.append(result)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(results.count(0), 1)
        self.assertEqual(len(results), 8)

    def test_bot_blocker_sliding_window_and_ban(self):
        blocker = RedisBotBlocker(
            self.client, self.hasher, namespace="v1:bot",
            threshold=2, window_seconds=2, ban_seconds=1,
        )
        self.assertEqual(blocker.record_404("1.2.3.4"), 0)
        time.sleep(0.5)
        self.assertEqual(blocker.record_404("1.2.3.4"), 1)
        self.assertGreater(blocker.blocked_for("1.2.3.4"), 0)
        time.sleep(1.2)
        self.assertEqual(blocker.blocked_for("1.2.3.4"), 0)
        time.sleep(1.2)
        self.assertEqual(blocker.record_404("1.2.3.4"), 0)

    def test_redis_error_raises_rate_limit_unavailable(self):
        bad_client = mock.MagicMock()
        bad_client.eval.side_effect = redis.ConnectionError("down")
        store = RedisFixedWindowStore(bad_client, self.hasher, namespace="v1:bad")
        limiter = RateLimiter(store=store)
        with self.assertRaises(RateLimitUnavailableError):
            limiter.check((RateLimitPolicy("x", 1, 1), "ip:1"))

    def test_fixed_window_direct_validation_parity(self):
        memory = MemoryFixedWindowStore()
        for store in (memory, self.store):
            with self.subTest(store=type(store).__name__), self.assertRaises(ValueError):
                store.consume_many([("a", 1, 60), ("a", 1, 60)])
            for bad in (("a", 0, 60), ("a", 1, 0), ("a", 1.5, 60), ("a", 1, 60.5)):
                with self.subTest(store=type(store).__name__, bad=bad), self.assertRaises(ValueError):
                    store.consume_many([bad])

    def test_lua_stores_exact_integer_microsecond_timestamps(self):
        cooldown = RedisResetCooldown(
            self.client, self.hasher, namespace="v1:exact-cooldown", ttl_seconds=60
        )
        self.assertEqual(cooldown.try_start("key"), 0)
        raw = self.client.get(self.hasher.key("v1:exact-cooldown", "key"))
        self.assertRegex(raw, r"^\d+$")
        self.assertGreater(int(raw), 10**15)
        blocker = RedisBotBlocker(
            self.client, self.hasher, namespace="v1:exact-bot",
            threshold=1, window_seconds=60, ban_seconds=60,
        )
        self.assertEqual(blocker.record_404("ip"), 60)
        raw_times, raw_blocked = self.client.hmget(
            self.hasher.key("v1:exact-bot", "ip"), "times", "blocked_until"
        )
        self.assertRegex(raw_times, r"^\d+$")
        self.assertRegex(raw_blocked, r"^\d+$")

    def test_memory_limit_rejection_fails_closed(self):
        server = LocalRedis(maxmemory="1mb").start()
        try:
            client = redis.Redis.from_url(server.url, decode_responses=True)
            for index in range(100):
                try:
                    client.set(f"fill:{index}", "x" * 10000)
                except redis.ResponseError:
                    break
            store = RedisFixedWindowStore(
                client, RedisKeyHasher("test:oom:", self.secret), namespace="v1:oom"
            )
            limiter = RateLimiter(store=store)
            with self.assertRaises(RateLimitUnavailableError):
                limiter.check((RateLimitPolicy("x", 1, 60), "ip:1"))
            client.close()
        finally:
            server.stop()

    def test_corrupt_key_type_fails_closed_without_consume(self):
        key = self.hasher.key("v1:corrupt", "x:x")
        self.client.hset(key, mapping={"s": "oops", "c": "not-a-number"})
        store = RedisFixedWindowStore(self.client, self.hasher, namespace="v1:corrupt")
        limiter = RateLimiter(store=store)
        with self.assertRaises(RateLimitUnavailableError):
            limiter.check((RateLimitPolicy("x", 1, 60), "x"))

    def test_multiple_processes_share_table_quota(self):
        prefix = "test:process-rate-limit:"
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(8)
        results = ctx.Queue()
        procs = [
            ctx.Process(
                target=_consume_in_process,
                args=(self.server.url, prefix, self.secret, barrier, results),
            )
            for _ in range(8)
        ]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join(timeout=15)
            self.assertFalse(proc.is_alive())
        values = [results.get(timeout=2) for _ in procs]
        self.assertEqual(sum(1 for value in values if value == 0), 4)
        self.assertEqual(sum(1 for value in values if value > 0), 4)

    def test_multiple_processes_share_login_lockout_and_cooldown(self):
        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(4)
        results = ctx.Queue()
        procs = [
            ctx.Process(
                target=_login_failure_in_process,
                args=(self.server.url, "test:proc-login:", self.secret, barrier, results),
            )
            for _ in range(4)
        ]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join(timeout=15)
            self.assertFalse(proc.is_alive())
        locked = [results.get(timeout=2) for _ in procs]
        self.assertTrue(any(value > 0 for value in locked))

        barrier = ctx.Barrier(6)
        results = ctx.Queue()
        procs = [
            ctx.Process(
                target=_cooldown_in_process,
                args=(self.server.url, "test:proc-cooldown:", self.secret, barrier, results),
            )
            for _ in range(6)
        ]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join(timeout=15)
            self.assertFalse(proc.is_alive())
        values = [results.get(timeout=2) for _ in procs]
        self.assertEqual(values.count(0), 1)
        self.assertEqual(len(values), 6)


if __name__ == "__main__":
    unittest.main()
