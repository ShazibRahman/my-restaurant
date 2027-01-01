import logging
import multiprocessing
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import redis

from app.backend.config.redis import RedisConfig
from app.backend.config.redis_client import RedisClient
from app.backend.locks import (
    FileJobLock,
    JobLock,
    RedisJobLock,
    build_job_lock_from_env,
)
from app.backend.locks.job_lock_config import JobLockConfig
from tests.redis_test_support import LocalRedis


def _try_lock(url, prefix, name, barrier, results):
    client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=1, socket_connect_timeout=1)
    lock = RedisJobLock(client, prefix=prefix, ttl_seconds=30)
    barrier.wait(timeout=5)
    results.put(lock.acquire(name))


class FakeRedisClient:
    def __init__(self):
        self.values = {}
        self.expires = {}
        self.fail = False
        self.calls = []

    def set(self, key, value, *, nx=False, px=None):
        if self.fail:
            raise redis.ConnectionError("redis down")
        self.calls.append(("set", key, value, nx, px))
        if nx and key in self.values:
            return None
        self.values[key] = value
        if px is not None:
            self.expires[key] = px
        return True

    def eval(self, script, numkeys, *args):
        if self.fail:
            raise redis.ConnectionError("redis down")
        self.calls.append(("eval", script, numkeys, args))
        key, token = args
        if self.values.get(key) == token:
            del self.values[key]
            self.expires.pop(key, None)
            return 1
        return 0


class RedisConfigTests(unittest.TestCase):
    def test_requires_url(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(ValueError):
                RedisConfig.from_env()
        with mock.patch.dict(os.environ, {"REDIS_URL": "  "}, clear=True):
            with self.assertRaises(ValueError):
                RedisConfig.from_env()
        with mock.patch.dict(os.environ, {"REDIS_URL": "redis://localhost:6379/0"}, clear=True):
            config = RedisConfig.from_env()
            self.assertEqual(config.url, "redis://localhost:6379/0")
            self.assertNotIn("localhost", repr(config))

    def test_rejects_invalid_urls_without_echoing_secrets(self):
        secret_url = "redis://user:supersecret@host:bad/0"
        with self.assertRaises(ValueError) as caught:
            RedisConfig(secret_url)
        self.assertNotIn("supersecret", str(caught.exception))
        for bad in ("not-a-url", "http://localhost:6379", "redis://localhost:notaport/0",
                    "redis://localhost:6379/abc", "unix:///tmp/redis.sock"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                RedisConfig(bad)
        for good in ("redis://host:6379", "rediss://user:secret@host:6379?ssl_cert_reqs=required",
                     "redis://:pass@host:6379/0"):
            with self.subTest(good=good):
                self.assertEqual(RedisConfig(good).url, good)


class RedisClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalRedis().start()
        cls.other_server = LocalRedis().start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()
        cls.other_server.stop()

    def setUp(self):
        RedisClient.reset()

    def tearDown(self):
        RedisClient.reset()

    def test_singleton_reuses_client_and_rejects_different_url(self):
        first = RedisClient.get(self.server.url)
        second = RedisClient.get(self.server.url)
        self.assertIs(first, second)
        with self.assertRaises(ValueError):
            RedisClient.get(self.other_server.url)

    def test_ping_and_reset_close_client(self):
        client = RedisClient.get(self.server.url)
        self.assertTrue(client.ping())
        RedisClient.reset()
        self.assertIsNone(RedisClient._client)
        self.assertTrue(client.ping())


class RedisJobLockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalRedis().start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        self.client = redis.Redis.from_url(self.server.url, decode_responses=True)
        self.client.flushdb()

    def tearDown(self):
        self.client.close()

    def test_acquire_release_and_ttl(self):
        lock = RedisJobLock(self.client, prefix="my-restaurant:job-lock:", ttl_seconds=90)
        self.assertTrue(lock.acquire("cleanup"))
        self.assertFalse(lock.acquire("cleanup"))
        self.assertGreater(self.client.pttl("my-restaurant:job-lock:cleanup"), 85_000)
        self.assertLessEqual(self.client.pttl("my-restaurant:job-lock:cleanup"), 90_000)
        lock.release("cleanup")
        self.assertFalse(self.client.exists("my-restaurant:job-lock:cleanup"))
        self.assertTrue(lock.acquire("cleanup"))
        lock.release("cleanup")

    def test_ttl_fraction_is_millisecond_ceil(self):
        fake = FakeRedisClient()
        lock = RedisJobLock(fake, prefix="app:", ttl_seconds=1.2)
        self.assertTrue(lock.acquire("job"))
        self.assertEqual(fake.calls[0], ("set", "app:job", fake.values["app:job"], True, 1200))

    def test_old_owner_cannot_release_new_owner_lock(self):
        first = RedisJobLock(self.client, prefix="app:", ttl_seconds=0.3)
        second = RedisJobLock(self.client, prefix="app:", ttl_seconds=30)
        self.assertTrue(first.acquire("job"))
        time.sleep(0.5)
        self.assertTrue(second.acquire("job"))
        first.release("job")
        self.assertEqual(self.client.get("app:job"), second._tokens["job"][-1])
        second.release("job")
        self.assertFalse(self.client.exists("app:job"))

    def test_same_instance_stale_release_does_not_drop_newer_lease(self):
        lock = RedisJobLock(self.client, prefix="app:", ttl_seconds=0.3)
        self.assertTrue(lock.acquire("job"))
        time.sleep(0.5)
        self.assertTrue(lock.acquire("job"))
        self.assertEqual(len(lock._tokens["job"]), 2)
        lock.release("job")
        self.assertTrue(self.client.exists("app:job"))
        self.assertEqual(self.client.get("app:job"), lock._tokens["job"][-1])
        lock.release("job")
        self.assertFalse(self.client.exists("app:job"))

    def test_expired_lock_can_be_acquired(self):
        first = RedisJobLock(self.client, prefix="app:", ttl_seconds=0.3)
        second = RedisJobLock(self.client, prefix="app:", ttl_seconds=5)
        self.assertTrue(first.acquire("job"))
        self.assertFalse(second.acquire("job"))
        time.sleep(0.5)
        self.assertTrue(second.acquire("job"))
        second.release("job")

    def test_redis_failure_acquire_returns_false_and_logs(self):
        fake = FakeRedisClient()
        fake.fail = True
        lock = RedisJobLock(fake, prefix="app:", ttl_seconds=5)
        with self.assertLogs("restaurant.locks", level="WARNING") as logs:
            self.assertFalse(lock.acquire("job"))
        self.assertIn("job_lock_acquire_failed", "\n".join(logs.output))

    def test_invalid_constructor_config_and_release_failure(self):
        for kwargs in ({"prefix": " ", "ttl_seconds": 5}, {"prefix": "app:", "ttl_seconds": 0},
                       {"prefix": "app:", "ttl_seconds": float("nan")}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                RedisJobLock(self.client, **kwargs)
        fake = FakeRedisClient()
        lock = RedisJobLock(fake, prefix="app:", ttl_seconds=5)
        self.assertTrue(lock.acquire("job"))
        fake.fail = True
        with self.assertLogs("restaurant.locks", level="WARNING") as logs:
            lock.release("job")
        self.assertIn("job_lock_release_failed", "\n".join(logs.output))

    def test_independent_clients_and_processes_cannot_both_acquire(self):
        first = RedisJobLock(
            redis.Redis.from_url(self.server.url, decode_responses=True), prefix="app:", ttl_seconds=30
        )
        second = RedisJobLock(
            redis.Redis.from_url(self.server.url, decode_responses=True), prefix="app:", ttl_seconds=30
        )
        self.assertTrue(first.acquire("job"))
        self.assertFalse(second.acquire("job"))
        first.release("job")

        ctx = multiprocessing.get_context("spawn")
        barrier = ctx.Barrier(2)
        results = ctx.Queue()
        procs = [
            ctx.Process(target=_try_lock, args=(self.server.url, "app:", "multi", barrier, results))
            for _ in range(2)
        ]
        for proc in procs:
            proc.start()
        for proc in procs:
            proc.join(timeout=10)
            self.assertFalse(proc.is_alive())
        values = sorted(results.get(timeout=2) for _ in procs)
        self.assertEqual(values, [False, True])


class JobLockConfigTests(unittest.TestCase):
    def test_default_backend_is_file_and_dir_override(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True):
            config = JobLockConfig.from_env(Path(tmp))
            self.assertEqual(config.backend, "file")
            self.assertEqual(config.lock_dir, Path(tmp))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"JOB_LOCK_DIR": str(Path(tmp) / "locks")}, clear=True
        ):
            config = JobLockConfig.from_env(Path(tmp))
            self.assertEqual(config.lock_dir, Path(tmp) / "locks")

    def test_legacy_memcached_errors_clearly(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, {"JOB_LOCK_BACKEND": "memcached"}, clear=True
        ):
            with self.assertRaises(ValueError) as caught:
                JobLockConfig.from_env(Path(tmp))
        message = str(caught.exception)
        self.assertIn("memcached", message.lower())
        self.assertIn("redis", message.lower())

    def test_unknown_backend_errors(self):
        env = {
            "JOB_LOCK_BACKEND": "soup",
            "JOB_LOCK_REDIS_PREFIX": "app:",
            "JOB_LOCK_TTL_SECONDS": "5",
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(
            os.environ, env, clear=True
        ):
            with self.assertRaises(ValueError) as caught:
                JobLockConfig.from_env(Path(tmp))
            self.assertIn("Unknown JOB_LOCK_BACKEND", str(caught.exception))

    def test_redis_requires_prefix_and_positive_ttl(self):
        base = {
            "JOB_LOCK_BACKEND": "redis",
            "JOB_LOCK_REDIS_PREFIX": "restaurant:job-lock:",
            "JOB_LOCK_TTL_SECONDS": "30",
        }
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, base, clear=True):
            config = JobLockConfig.from_env(Path(tmp))
            self.assertEqual(config.backend, "redis")
            self.assertEqual(config.redis_prefix, "restaurant:job-lock:")
            self.assertEqual(config.ttl_seconds, 30.0)
        for env in (
            {k: v for k, v in base.items() if k != "JOB_LOCK_REDIS_PREFIX"},
            {k: v for k, v in base.items() if k != "JOB_LOCK_TTL_SECONDS"},
            {**base, "JOB_LOCK_REDIS_PREFIX": " "},
            {**base, "JOB_LOCK_TTL_SECONDS": "0"},
            {**base, "JOB_LOCK_TTL_SECONDS": "nan"},
        ):
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, env, clear=True):
                with self.subTest(env=env), self.assertRaises(ValueError):
                    JobLockConfig.from_env(Path(tmp))

    def test_factory_builds_file_and_redis_requires_injected_client(self):
        from app.backend.locks import build_job_lock
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsInstance(build_job_lock_from_env(Path(tmp)), FileJobLock)
        config = JobLockConfig("redis", lock_dir=Path("."), redis_prefix="app:", ttl_seconds=5)
        with self.assertRaises(ValueError):
            build_job_lock(config)
        with self.assertRaises(ValueError):
            JobLockConfig("garbage", lock_dir=Path("."))
        with self.assertRaises(ValueError):
            JobLockConfig("redis", lock_dir=Path("."), redis_prefix="", ttl_seconds=5)


class JobLockContractTests(unittest.TestCase):
    def test_adapters_inherit_job_lock(self):
        with self.assertRaises(TypeError):
            JobLock()
        self.assertTrue(issubclass(FileJobLock, JobLock))
        self.assertTrue(issubclass(RedisJobLock, JobLock))


if __name__ == "__main__":
    unittest.main()
