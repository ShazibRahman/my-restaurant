import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import redis

from app.backend.security.redis_key_hasher import RedisKeyHasher
from tests.redis_test_support import LocalRedis

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "unblock_bot.py"
SECRET = b"0123456789abcdef0123456789abcdef"


class UnblockBotScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = LocalRedis().start()
        cls.client = redis.Redis.from_url(cls.server.url, decode_responses=True)

    @classmethod
    def tearDownClass(cls):
        cls.client.close()
        cls.server.stop()

    def setUp(self):
        self.client.flushdb()
        self.prefix = "test:unblock:"
        self.hasher = RedisKeyHasher(self.prefix, SECRET)
        self.k1 = self.hasher.key("v1:bot", "203.0.113.10")
        self.k2 = self.hasher.key("v1:bot", "203.0.113.11")
        self.login = self.hasher.key("v1:login", "203.0.113.10|user")
        self.rate = self.hasher.key("v1:rate", "customer_menu:cust:abc")
        self.client.hset(self.k1, mapping={"times": "1", "blocked_until": "9"})
        self.client.hset(self.k2, mapping={"times": "2", "blocked_until": "9"})
        self.client.set(self.login, "1", ex=60)
        self.client.set(self.rate, "1", ex=60)

    def run_script(self, *args, backend="redis", redis_url=None, prefix=None):
        env = {
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "RATE_LIMIT_BACKEND": backend,
            "RATE_LIMIT_REDIS_PREFIX": prefix or self.prefix,
            "REDIS_URL": redis_url or self.server.url,
            "SECRET_KEY": SECRET.decode(),
            "DB_PATH": str(Path(tempfile.gettempdir()) / "unblock-bot-test.db"),
        }
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=15,
        )

    def test_unblock_one_ip_deletes_only_that_bot_key(self):
        result = self.run_script("203.0.113.10")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.client.exists(self.k1), 0)
        self.assertEqual(self.client.exists(self.k2), 1)
        self.assertEqual(self.client.exists(self.login), 1)
        self.assertEqual(self.client.exists(self.rate), 1)
        self.assertIn("unblocked", result.stdout.lower())
        self.assertNotIn(SECRET.decode(), result.stdout + result.stderr)
        self.assertNotIn(self.server.url, result.stdout + result.stderr)

    def test_unblock_handles_ipv6_canonical_and_ipv4_mapped_variants(self):
        mapped_key = self.hasher.key("v1:bot", "::ffff:203.0.113.12")
        direct_key = self.hasher.key("v1:bot", "203.0.113.12")
        self.client.hset(mapped_key, mapping={"times": "1", "blocked_until": "9"})
        self.client.hset(direct_key, mapping={"times": "1", "blocked_until": "9"})
        result = self.run_script("203.0.113.12")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.client.exists(mapped_key), 0)
        self.assertEqual(self.client.exists(direct_key), 0)

        ipv6_key = self.hasher.key("v1:bot", "2001:db8::1")
        self.client.hset(ipv6_key, mapping={"times": "1", "blocked_until": "9"})
        result = self.run_script("2001:0DB8:0:0:0:0:0:1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.client.exists(ipv6_key), 0)

    def test_unblock_all_escapes_glob_metacharacters_in_prefix(self):
        prefix = "test:unblock:[*?]:"
        hasher = RedisKeyHasher(prefix, SECRET)
        bot1 = hasher.key("v1:bot", "203.0.113.20")
        bot2 = hasher.key("v1:bot", "203.0.113.21")
        login = hasher.key("v1:login", "203.0.113.20|user")
        self.client.hset(bot1, mapping={"times": "1", "blocked_until": "9"})
        self.client.hset(bot2, mapping={"times": "1", "blocked_until": "9"})
        self.client.set(login, "1", ex=60)
        result = self.run_script("--all", prefix=prefix)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.client.exists(bot1), 0)
        self.assertEqual(self.client.exists(bot2), 0)
        self.assertEqual(self.client.exists(login), 1)

    def test_empty_match_and_redis_error_do_not_leak_secret_or_url(self):
        result = self.run_script("198.51.100.20")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("deleted_keys=0", result.stdout)

        secret_url = "redis://:supersecret@127.0.0.1:1/0"
        result = self.run_script("203.0.113.10", redis_url=secret_url)
        self.assertEqual(result.returncode, 1)
        self.assertIn("Redis unavailable", result.stderr)
        self.assertNotIn("supersecret", result.stdout + result.stderr)
        self.assertEqual(self.client.exists(self.k1), 1)

    def test_invalid_backend_prints_error_without_traceback(self):
        result = self.run_script("203.0.113.10", backend="bogus")
        self.assertEqual(result.returncode, 2)
        self.assertIn("error:", result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.client.exists(self.k1), 1)

    def test_unblock_all_deletes_only_bot_namespace(self):
        self.client.set("other:prefix:v1:bot:keep", "1", ex=60)
        result = self.run_script("--all")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.client.exists(self.k1), 0)
        self.assertEqual(self.client.exists(self.k2), 0)
        self.assertEqual(self.client.exists(self.login), 1)
        self.assertEqual(self.client.exists(self.rate), 1)
        self.assertEqual(self.client.exists("other:prefix:v1:bot:keep"), 1)
        self.assertIn("deleted 2", result.stdout)

    def test_memory_backend_does_not_modify_redis_and_gives_restart_guidance(self):
        result = self.run_script("203.0.113.10", backend="memory")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.client.exists(self.k1), 1)
        self.assertIn("restart", result.stderr.lower())

    def test_invalid_ip_is_rejected_without_deleting(self):
        result = self.run_script("not-an-ip")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.client.exists(self.k1), 1)
        self.assertIn("invalid", result.stderr.lower())

    def test_help_documents_usage_and_safety(self):
        result = self.run_script("--help")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Examples:", result.stdout)
        self.assertIn("v1:bot only", result.stdout)
        self.assertIn("--all", result.stdout)
        self.assertIn("restart", result.stdout.lower())


if __name__ == "__main__":
    unittest.main()
