import asyncio
import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

import httpx
import redis
from fastapi.testclient import TestClient

import tests.helpers as helpers
from app.backend.config.rate_limit import RateLimitConfig
from app.backend.config.rate_limit_backend import RateLimitBackendConfig
from app.backend.config.redis_client import RedisClient
from app.backend.exceptions.rate_limit_unavailable_error import RateLimitUnavailableError
from app.backend.locks import RedisJobLock
from app.backend.security import RateLimitPolicy, RateLimiter, RequestLimiter
from app.backend.security.memory_fixed_window_store import MemoryFixedWindowStore
from app.backend.security.redis_bot_blocker import RedisBotBlocker
from app.backend.security.redis_fixed_window_store import RedisFixedWindowStore
from app.backend.security.redis_login_throttle_store import RedisLoginThrottleStore
from app.backend.security.redis_reset_cooldown import RedisResetCooldown
from tests.fake_email_sender import FakeEmailSender
from tests.redis_test_support import LocalRedis


class BrokenRateLimiter:
    def check(self, *args, **kwargs):
        raise RateLimitUnavailableError("down")


class BrokenLoginThrottle:
    lock_seconds = 300

    def locked_for(self, key):
        raise RateLimitUnavailableError("down")

    def record_failure(self, key):
        raise RateLimitUnavailableError("down")

    def record_success(self, key):
        raise RateLimitUnavailableError("down")


class BrokenCooldown:
    def try_start(self, key):
        raise RateLimitUnavailableError("down")

    def remaining(self, key):
        raise RateLimitUnavailableError("down")

    def clear(self, key):
        raise RateLimitUnavailableError("down")


class BrokenPostBotBlocker:
    threshold = 2
    window_seconds = 60
    ban_seconds = 60

    def blocked_for(self, client_ip):
        return 0

    def record_404(self, *args):
        raise RateLimitUnavailableError("down")


class BrokenSuccessLoginThrottle:
    lock_seconds = 300

    def locked_for(self, key):
        return 0

    def record_failure(self, key):
        raise RateLimitUnavailableError("down")

    def record_success(self, key):
        raise RateLimitUnavailableError("down")


class SlowFirstRequestLimiter:
    def __init__(self):
        self.first = True
        self.lock = threading.Lock()

    def check(self, key, *, is_write=False):
        with self.lock:
            first = self.first
            self.first = False
        if first:
            time.sleep(0.6)
        return 0


class RedisAppIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalRedis().start()

    @classmethod
    def tearDownClass(cls):
        cls.server.stop()

    def setUp(self):
        helpers.reset_redis_client()
        self.tmp = tempfile.TemporaryDirectory()
        self.apps = []
        self.clients = []

    def tearDown(self):
        for client in self.clients:
            client.close()
        for app in self.apps:
            app.state.database.dispose()
        helpers.reset_redis_client()
        self.tmp.cleanup()

    def env(self, *, rate_backend="redis", job_backend="redis", **extra):
        prefix = uuid.uuid4().hex
        env = {
            "REDIS_URL": self.server.url,
            "RATE_LIMIT_BACKEND": rate_backend,
            "RATE_LIMIT_REDIS_PREFIX": f"test:{prefix}:rate:",
            "JOB_LOCK_BACKEND": job_backend,
            "JOB_LOCK_REDIS_PREFIX": f"test:{prefix}:job-lock:",
            "JOB_LOCK_TTL_SECONDS": "30",
            "BOT_404_THRESHOLD": "2",
            "BOT_404_WINDOW": "300",
            "BOT_404_BAN": "60",
        }
        env.update(extra)
        return env

    def make(self, env, subdir="a", **kwargs):
        tmp = Path(self.tmp.name) / subdir
        tmp.mkdir(parents=True, exist_ok=True)
        with mock.patch.dict(os.environ, env, clear=True):
            app, _ = helpers.make_app(str(tmp), **kwargs)
        self.apps.append(app)
        return app

    def assert_redis_wiring(self, app):
        self.assertIsInstance(app.state.job_lock, RedisJobLock)
        self.assertIsInstance(app.state.rate_limiter._store, RedisFixedWindowStore)
        self.assertIsInstance(app.state.request_limiter._store, RedisFixedWindowStore)
        self.assertIsInstance(app.state.password_reset_limiter._store, RedisFixedWindowStore)
        self.assertIsInstance(app.state.login_throttle._store, RedisLoginThrottleStore)
        self.assertIsInstance(app.state.reset_cooldown, RedisResetCooldown)
        self.assertIsInstance(app.state.account_email_cooldown, RedisResetCooldown)
        self.assertIsInstance(app.state.bot_blocker, RedisBotBlocker)

    def test_all_state_mechanisms_are_wired_and_shared_between_app_instances(self):
        env = self.env()
        config = RateLimitConfig(
            customer_menu=RateLimitPolicy("customer_menu", 1, 60),
            failed_login_limit=2,
            failed_login_window_seconds=300,
            failed_login_lock_seconds=300,
            global_read_limit=1,
            global_write_limit=1,
            global_window_seconds=60,
        )
        app1 = self.make(env, subdir="a", rate_limit_config=config)
        app2 = self.make({**env}, subdir="b", rate_limit_config=config)
        self.assert_redis_wiring(app1)
        self.assert_redis_wiring(app2)

        policy = RateLimitPolicy("shared_menu", 1, 60)
        self.assertEqual(app1.state.rate_limiter.check((policy, "cust:shared")), 0)
        self.assertGreater(app2.state.rate_limiter.check((policy, "cust:shared")), 0)

        self.assertEqual(app1.state.request_limiter.check("1.2.3.4"), 0)
        self.assertGreater(app2.state.request_limiter.check("1.2.3.4"), 0)

        app1.state.login_throttle.record_failure("ip|user")
        app1.state.login_throttle.record_failure("ip|user")
        self.assertGreater(app2.state.login_throttle.locked_for("ip|user"), 0)

        self.assertEqual(app1.state.reset_cooldown.try_start("ip|owner"), 0)
        self.assertGreater(app2.state.reset_cooldown.try_start("ip|owner"), 0)

        self.assertEqual(app1.state.account_email_cooldown.try_start("account-email:1"), 0)
        self.assertGreater(app2.state.account_email_cooldown.try_start("account-email:1"), 0)

        self.assertEqual(app1.state.bot_blocker.record_404("5.6.7.8"), 0)
        self.assertGreater(app2.state.bot_blocker.record_404("5.6.7.8"), 0)
        self.assertGreater(app1.state.bot_blocker.blocked_for("5.6.7.8"), 0)

    def test_memory_and_file_defaults_create_no_redis_client(self):
        env = self.env(rate_backend="memory", job_backend="file")
        self.make(env, subdir="no-redis")
        self.assertIsNone(RedisClient._client)

    def test_two_apps_reference_count_redis_client_across_shutdowns(self):
        env = self.env()
        app1 = self.make(env, subdir="ref1")
        app2 = self.make(env, subdir="ref2")
        self.assertEqual(RedisClient.reference_count(), 2)
        with helpers.test_client(app1):
            pass
        self.assertIsNotNone(RedisClient._client)
        self.assertEqual(RedisClient.reference_count(), 1)
        with helpers.test_client(app2):
            pass
        self.assertIsNone(RedisClient._client)

    def test_async_middleware_offloads_sync_limiter_work(self):
        app = self.make(
            self.env(rate_backend="memory", job_backend="file"), subdir="offload"
        )
        app.state.request_limiter = SlowFirstRequestLimiter()

        async def scenario():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                first = asyncio.create_task(client.get("/"))
                await asyncio.sleep(0.05)
                started = time.monotonic()
                second = await client.get("/")
                elapsed = time.monotonic() - started
                first_response = await first
                return first_response.status_code, second.status_code, elapsed

        first_status, second_status, elapsed = asyncio.run(scenario())
        self.assertEqual((first_status, second_status), (200, 200))
        self.assertLess(elapsed, 0.4)

    def test_only_selected_subsystem_uses_redis(self):
        env = self.env(rate_backend="memory", job_backend="redis")
        app = self.make(env)
        self.assertIsInstance(app.state.job_lock, RedisJobLock)
        self.assertIsInstance(app.state.rate_limiter._store, MemoryFixedWindowStore)

        env = self.env(rate_backend="redis", job_backend="file")
        app = self.make(env, subdir="b")
        self.assertIsInstance(app.state.rate_limiter._store, RedisFixedWindowStore)
        self.assertNotIsInstance(app.state.job_lock, RedisJobLock)

    def test_rate_limit_backend_config_and_prefix_overlap(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            config = RateLimitBackendConfig.from_env()
            self.assertEqual(config.backend, "memory")
        with mock.patch.dict(os.environ, {"RATE_LIMIT_BACKEND": "redis"}, clear=True):
            with self.assertRaises(ValueError):
                RateLimitBackendConfig.from_env()
        with mock.patch.dict(os.environ, {"RATE_LIMIT_BACKEND": "bogus"}, clear=True):
            with self.assertRaises(ValueError):
                RateLimitBackendConfig.from_env()
        env = self.env()
        env["RATE_LIMIT_REDIS_PREFIX"] = env["JOB_LOCK_REDIS_PREFIX"]
        with self.assertRaises(ValueError):
            self.make(env, subdir="overlap")

    def test_startup_failure_is_clear_and_releases_client_without_secret(self):
        env = self.env(REDIS_URL="redis://:supersecret@127.0.0.1:1/0")
        with self.assertRaises(RuntimeError) as caught:
            self.make(env)
        message = str(caught.exception)
        self.assertIn("Redis is unavailable", message)
        self.assertNotIn("supersecret", message)
        self.assertIsNone(RedisClient._client)

    def test_startup_failure_after_ping_releases_client(self):
        env = self.env(ACCOUNT_RESET_TTL_SECONDS="bad")
        with self.assertRaises(ValueError):
            self.make(env)
        self.assertIsNone(RedisClient._client)

    def test_legacy_memcached_startup_error(self):
        env = self.env(job_backend="memcached")
        with self.assertRaises(ValueError) as caught:
            self.make(env)
        self.assertIn("redis", str(caught.exception).lower())

    def test_runtime_outage_returns_503_and_recovers_after_restart(self):
        server = LocalRedis().start()
        try:
            env = self.env(REDIS_URL=server.url)
            app = self.make(env)
            client = helpers.test_client(app)
            self.clients.append(client)
            self.assertEqual(client.get("/").status_code, 200)
            server._terminate()
            down = client.get("/")
            self.assertEqual(down.status_code, 503)
            server.start()
            self.assertEqual(client.get("/").status_code, 200)
        finally:
            server.stop()

    def test_route_failure_returns_503_not_swallowed(self):
        env = self.env()
        app = self.make(env)
        client = helpers.test_client(app)
        self.clients.append(client)
        app.state.request_limiter = RequestLimiter(limit=1000, write_limit=1000)
        client.post("/admin/login", data={"username": "admin", "password": "wrong"})
        app.state.login_throttle = BrokenLoginThrottle()
        response = client.post("/admin/login", data={"username": "admin", "password": "wrong"},
                               follow_redirects=False)
        self.assertEqual(response.status_code, 503)
        app.state.rate_limiter = BrokenRateLimiter()
        response = client.get("/t/not-a-token")
        self.assertEqual(response.status_code, 503)

        app.state.login_throttle = BrokenSuccessLoginThrottle()
        failed = client.post("/admin/login", data={"username": "admin", "password": "wrong"})
        self.assertEqual(failed.status_code, 503)
        success = client.post("/admin/login", data={"username": "admin", "password": "s3cretpass"})
        self.assertEqual(success.status_code, 503)
        app.state.bot_blocker = BrokenPostBotBlocker()
        post_404 = client.get("/missing-path")
        self.assertEqual(post_404.status_code, 503)

    def test_admin_dependency_and_password_reset_fail_closed(self):
        env = self.env()
        sender = FakeEmailSender()
        app = self.make(
            env, subdir="reset", email_sender=sender,
            admin_username="owner@example.com", public_base_url="http://testserver",
        )
        client = helpers.test_client(app)
        self.clients.append(client)
        admin = helpers.test_client(app)
        self.clients.append(admin)
        helpers.login_admin(admin, username="owner@example.com", password="s3cretpass")
        app.state.rate_limiter = BrokenRateLimiter()
        self.assertEqual(admin.get("/admin/orders").status_code, 503)

        app.state.rate_limiter = RateLimiter(store=MemoryFixedWindowStore())
        app.state.password_reset_limiter = RequestLimiter(limit=5, write_limit=5, window_seconds=900)
        app.state.reset_cooldown = BrokenCooldown()
        response = client.post(
            "/admin/forgot-password", data={"email": "owner@example.com"}, follow_redirects=False
        )
        self.assertEqual(response.status_code, 503)
        self.assertEqual(sender.sent, [])

    def test_shutdown_releases_shared_redis_client(self):
        server = LocalRedis().start()
        try:
            env = self.env(REDIS_URL=server.url)
            with mock.patch.dict(os.environ, env, clear=True):
                app, _ = helpers.make_app(self.tmp.name)
            self.apps.append(app)
            with helpers.test_client(app):
                pass
            self.assertIsNone(RedisClient._client)
        finally:
            server.stop()


if __name__ == "__main__":
    unittest.main()
