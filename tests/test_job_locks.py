import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.backend.locks import FileJobLock, JobLock, MemcachedJobLock, build_job_lock_from_env
from app.backend.config.memcached import MemcachedConfig
from app.backend.config.memcached_client import MemcachedClient


class FakeMemcacheClient:
    def __init__(self):
        self.values = {}
        self.fail = False
        self.calls = []

    def add(self, key, value, expire=0, noreply=True):
        if self.fail:
            raise OSError("memcached down")
        self.calls.append(("add", key, value, expire, noreply))
        if key in self.values:
            return False
        self.values[key] = value
        return True

    def get(self, key):
        if self.fail:
            raise OSError("memcached down")
        return self.values.get(key)

    def delete(self, key):
        if self.fail:
            raise OSError("memcached down")
        self.values.pop(key, None)
        return True


class JobLockContractTests(unittest.TestCase):
    def test_job_lock_is_abstract_and_adapters_inherit_it(self):
        with self.assertRaises(TypeError):
            JobLock()
        self.assertTrue(issubclass(FileJobLock, JobLock))
        self.assertTrue(issubclass(MemcachedJobLock, JobLock))


class FileJobLockTests(unittest.TestCase):
    def test_second_instance_cannot_acquire_and_release_allows_next(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            first = FileJobLock(path)
            second = FileJobLock(path)
            self.assertTrue(first.acquire("image_cleanup"))
            self.assertFalse(second.acquire("image_cleanup"))
            self.assertTrue((path / "image_cleanup.lock").exists())
            first.release("image_cleanup")
            self.assertTrue(second.acquire("image_cleanup"))
            second.release("image_cleanup")

    def test_different_names_are_independent_and_double_release_is_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            lock = FileJobLock(Path(tmp) / "missing" / "locks")
            self.assertTrue(lock.acquire("one"))
            self.assertTrue(lock.acquire("two"))
            lock.release("one")
            lock.release("one")
            self.assertTrue(lock.acquire("one"))
            lock.release("two")
            lock.release("one")


class MemcachedJobLockTests(unittest.TestCase):
    def test_acquire_uses_add_and_release_deletes_owned_token(self):
        client = FakeMemcacheClient()
        lock = MemcachedJobLock(client, prefix="app:", ttl_seconds=90)
        self.assertTrue(lock.acquire("cleanup"))
        self.assertIn("app:cleanup", client.values)
        self.assertEqual(client.calls[0][0], "add")
        self.assertEqual(client.calls[0][3], 90)
        self.assertFalse(client.calls[0][4])
        self.assertFalse(lock.acquire("cleanup"))
        lock.release("cleanup")
        self.assertNotIn("app:cleanup", client.values)

    def test_release_does_not_delete_another_owners_token(self):
        client = FakeMemcacheClient()
        lock = MemcachedJobLock(client)
        self.assertTrue(lock.acquire("cleanup"))
        client.values["my-restaurant:lock:cleanup"] = "someone-else"
        lock.release("cleanup")
        self.assertEqual(client.values["my-restaurant:lock:cleanup"], "someone-else")

    def test_memcached_failures_are_logged_and_skipped(self):
        client = FakeMemcacheClient()
        client.fail = True
        lock = MemcachedJobLock(client)
        with self.assertLogs("restaurant.locks", level="WARNING") as logs:
            self.assertFalse(lock.acquire("cleanup"))
            lock.release("cleanup")
        self.assertTrue(any("job_lock" in line for line in logs.output))


class MemcachedClientTests(unittest.TestCase):
    def setUp(self):
        MemcachedClient.reset()

    def tearDown(self):
        MemcachedClient.reset()

    def test_returns_one_client_for_same_config(self):
        with mock.patch("app.backend.config.memcached_client.Client") as client_cls:
            first = MemcachedClient.get("cache.local", 11211)
            second = MemcachedClient.get("cache.local", 11211)
            self.assertIs(first, second)
            client_cls.assert_called_once_with(("cache.local", 11211), connect_timeout=1.0, timeout=1.0)

    def test_get_fast_path_after_initialized(self):
        with mock.patch("app.backend.config.memcached_client.Client") as client_cls:
            first = MemcachedClient.get("cache.local", 11211)
            lock = mock.MagicMock()
            lock.__enter__.side_effect = AssertionError("should not lock")
            with mock.patch.object(MemcachedClient, "_lock", lock):
                second = MemcachedClient.get("cache.local", 11211)
        self.assertIs(first, second)
        self.assertEqual(client_cls.call_count, 1)

    def test_memcached_config_builds_client_lazily(self):
        env = {
            "MEMCACHED_HOST": "cache.local",
            "MEMCACHED_PORT": "11211",
            "MEMCACHED_PREFIX": "restaurant:",
            "JOB_LOCK_TTL_SECONDS": "300",
        }
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch("app.backend.config.memcached_client.Client") as client_cls:
            config = MemcachedConfig.from_env()
            client_cls.assert_not_called()
            config.client()
            client_cls.assert_called_once_with(("cache.local", 11211), connect_timeout=1.0, timeout=1.0)


class JobLockFactoryTests(unittest.TestCase):
    def setUp(self):
        MemcachedClient.reset()

    def tearDown(self):
        MemcachedClient.reset()

    def test_defaults_to_file_backend(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {}, clear=True):
                lock = build_job_lock_from_env(Path(tmp) / "data")
            self.assertIsInstance(lock, FileJobLock)
            self.assertTrue(lock.acquire("one"))
            self.assertTrue((Path(tmp) / "data" / "one.lock").exists())
            lock.release("one")

    def test_file_backend_respects_override_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"JOB_LOCK_BACKEND": "file", "JOB_LOCK_DIR": str(Path(tmp) / "locks")}
            with mock.patch.dict(os.environ, env, clear=True):
                lock = build_job_lock_from_env(Path(tmp) / "data")
            self.assertTrue(lock.acquire("one"))
            self.assertTrue((Path(tmp) / "locks" / "one.lock").exists())
            lock.release("one")

    def test_memcached_backend_builds_client(self):
        env = {
            "JOB_LOCK_BACKEND": "memcached",
            "MEMCACHED_HOST": "cache.local",
            "MEMCACHED_PORT": "11212",
            "JOB_LOCK_TTL_SECONDS": "90",
            "MEMCACHED_PREFIX": "restaurant:",
        }
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch("app.backend.config.memcached_client.Client") as client_cls:
                lock = build_job_lock_from_env(Path(tmp))
                other = build_job_lock_from_env(Path(tmp))
        client_cls.assert_called_once_with(("cache.local", 11212), connect_timeout=1.0, timeout=1.0)
        self.assertIsInstance(lock, MemcachedJobLock)
        self.assertIs(lock.client, other.client)
        self.assertEqual(lock.prefix, "restaurant:")
        self.assertEqual(lock.ttl_seconds, 90.0)

    def test_invalid_or_missing_backend_config_raises(self):
        base = {
            "JOB_LOCK_BACKEND": "memcached",
            "MEMCACHED_HOST": "cache.local",
            "MEMCACHED_PORT": "11211",
            "JOB_LOCK_TTL_SECONDS": "300",
            "MEMCACHED_PREFIX": "restaurant:",
        }
        cases = [
            {"JOB_LOCK_BACKEND": "redis"},
            {**base, "MEMCACHED_PORT": "bad"},
            {**base, "MEMCACHED_PORT": "70000"},
            {**base, "JOB_LOCK_TTL_SECONDS": "0"},
            {**base, "JOB_LOCK_TTL_SECONDS": "bad"},
            {k: v for k, v in base.items() if k != "MEMCACHED_HOST"},
            {k: v for k, v in base.items() if k != "MEMCACHED_PORT"},
            {k: v for k, v in base.items() if k != "JOB_LOCK_TTL_SECONDS"},
            {k: v for k, v in base.items() if k != "MEMCACHED_PREFIX"},
            {**base, "MEMCACHED_PREFIX": "   "},
        ]
        with tempfile.TemporaryDirectory() as tmp:
            for env in cases:
                with self.subTest(env=env), \
                        mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch("app.backend.config.memcached_client.Client"):
                    with self.assertRaises(ValueError):
                        build_job_lock_from_env(Path(tmp))


if __name__ == "__main__":
    unittest.main()
