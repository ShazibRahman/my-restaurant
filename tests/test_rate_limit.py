import os
import threading
import unittest
from unittest import mock

from app.backend.config.rate_limit import RateLimitConfig
from app.backend.security import RateLimitPolicy, RateLimiter
from tests.test_security import FakeClock


class RateLimitPolicyTests(unittest.TestCase):
    def test_rejects_invalid_limit_or_window(self):
        for kwargs in (
            {"name": "", "limit": 1, "window_seconds": 60},
            {"name": "x", "limit": 0, "window_seconds": 60},
            {"name": "x", "limit": 1, "window_seconds": 0},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                RateLimitPolicy(**kwargs)


class RateLimiterTests(unittest.TestCase):
    def test_expires_windows_and_reports_retry_after(self):
        clock = FakeClock()
        limiter = RateLimiter(clock=clock)
        policy = RateLimitPolicy("menu", 2, 60)
        self.assertEqual(limiter.check((policy, "cust:a")), 0)
        self.assertEqual(limiter.check((policy, "cust:a")), 0)
        self.assertEqual(limiter.check((policy, "cust:a")), 60)
        clock.advance(59)
        self.assertEqual(limiter.check((policy, "cust:a")), 1)
        clock.advance(1)
        self.assertEqual(limiter.check((policy, "cust:a")), 0)

    def test_multiple_rules_are_atomic_and_return_max_retry(self):
        clock = FakeClock()
        limiter = RateLimiter(clock=clock)
        session = RateLimitPolicy("place_session", 2, 60)
        table = RateLimitPolicy("place_table", 1, 30)
        rules = ((session, "cust:a"), (table, "table:1:1"))
        self.assertEqual(limiter.check(*rules), 0)
        self.assertEqual(limiter.check(*rules), 30)
        # Denied call must not have consumed the session bucket.
        clock.advance(30)
        self.assertEqual(limiter.check(*rules), 0)
        self.assertEqual(limiter.check(*rules), 30)

    def test_identities_and_policy_names_are_independent(self):
        clock = FakeClock()
        limiter = RateLimiter(clock=clock)
        first = RateLimitPolicy("menu", 1, 60)
        second = RateLimitPolicy("place", 1, 60)
        self.assertEqual(limiter.check((first, "cust:a")), 0)
        self.assertGreater(limiter.check((first, "cust:a")), 0)
        self.assertEqual(limiter.check((first, "cust:b")), 0)
        self.assertEqual(limiter.check((second, "cust:a")), 0)

    def test_duplicate_bucket_in_one_check_is_rejected(self):
        limiter = RateLimiter(clock=FakeClock())
        policy = RateLimitPolicy("menu", 2, 60)
        with self.assertRaises(ValueError):
            limiter.check((policy, "cust:a"), (policy, "cust:a"))

    def test_concurrent_checks_never_exceed_limit(self):
        limiter = RateLimiter(clock=FakeClock())
        policy = RateLimitPolicy("menu", 10, 60)
        barrier = threading.Barrier(20)
        results = []
        lock = threading.Lock()

        def worker():
            barrier.wait(timeout=5)
            result = limiter.check((policy, "cust:shared"))
            with lock:
                results.append(result)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(sum(1 for result in results if result == 0), 10)
        self.assertEqual(sum(1 for result in results if result > 0), 10)

    def test_entry_cap_bounds_memory_for_unique_keys(self):
        limiter = RateLimiter(max_entries=2, clock=FakeClock())
        policy = RateLimitPolicy("ip", 1, 60)
        for index in range(5):
            limiter.check((policy, f"ip:10.0.0.{index}"))
        self.assertLessEqual(len(limiter), 2)


class RateLimitConfigTests(unittest.TestCase):
    def test_defaults_and_env_overrides(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            config = RateLimitConfig.from_env()
            self.assertEqual(
                (config.customer_menu.name, config.customer_menu.limit, config.customer_menu.window_seconds),
                ("customer_menu", 60, 60),
            )
            self.assertEqual((config.order_place_session.limit, config.order_place_table.limit), (3, 10))
            self.assertEqual((config.order_modify_session.limit, config.order_modify_table.limit), (30, 60))
            self.assertEqual((config.staff_requests.limit, config.super_admin_requests.limit), (120, 120))
            self.assertEqual((config.invalid_qr.limit, config.invalid_qr.window_seconds), (10, 60))
            self.assertEqual(config.max_entries, 10_000)
            self.assertEqual(
                (config.global_read_limit, config.global_write_limit, config.global_window_seconds),
                (240, 60, 60),
            )
            self.assertEqual(
                (
                    config.failed_login_limit,
                    config.failed_login_window_seconds,
                    config.failed_login_lock_seconds,
                ),
                (5, 300, 300),
            )

        env = {
            "RATE_LIMIT_CUSTOMER_MENU_LIMIT": "7",
            "RATE_LIMIT_CUSTOMER_MENU_WINDOW": "15",
            "RATE_LIMIT_ORDER_PLACE_SESSION_LIMIT": "2",
            "RATE_LIMIT_ORDER_PLACE_SESSION_WINDOW": "30",
            "RATE_LIMIT_STAFF_REQUESTS_LIMIT": "9",
            "RATE_LIMIT_MAX_ENTRIES": "123",
            "RATE_LIMIT_GLOBAL_IP_READ": "500",
            "RATE_LIMIT_FAILED_LOGIN_WINDOW": "120",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            config = RateLimitConfig.from_env()
            self.assertEqual(
                (config.customer_menu.limit, config.customer_menu.window_seconds), (7, 15)
            )
            self.assertEqual(
                (config.order_place_session.limit, config.order_place_session.window_seconds),
                (2, 30),
            )
            self.assertEqual(config.staff_requests.limit, 9)
            self.assertEqual(config.max_entries, 123)
            self.assertEqual(config.global_read_limit, 500)
            self.assertEqual(config.failed_login_window_seconds, 120)

        with mock.patch.dict(os.environ, {"RATE_LIMIT_CUSTOMER_MENU_LIMIT": "bad"}, clear=True):
            with self.assertRaises(ValueError):
                RateLimitConfig.from_env()

    def test_constructor_overrides(self):
        config = RateLimitConfig(
            customer_menu=RateLimitPolicy("customer_menu", 2, 10),
            max_entries=50,
        )
        self.assertEqual((config.customer_menu.limit, config.customer_menu.window_seconds), (2, 10))
        self.assertEqual(config.order_place_session.limit, 3)
        self.assertEqual(config.max_entries, 50)


if __name__ == "__main__":
    unittest.main()
