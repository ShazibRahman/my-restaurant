import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.backend.config import load_env_file
from app.backend.config.admin import AdminConfig
from app.backend.config.bot_blocker import BotBlockerConfig
from app.backend.config.image_cleanup import image_cleanup_grace_seconds
from app.backend.config.paths import resolve_db_path, resolve_upload_dir
from app.backend.config.public_url import resolve_public_base_url
from app.backend.config.secret import resolve_secret_key
from app.backend.config.timezone import restaurant_timezone


class TimezoneConfigTests(unittest.TestCase):
    def test_restaurant_timezone_env_and_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(str(restaurant_timezone()), "Asia/Kolkata")
        with mock.patch.dict(os.environ, {"RESTAURANT_TIMEZONE": "America/New_York"}, clear=True):
            self.assertEqual(str(restaurant_timezone()), "America/New_York")
        with mock.patch.dict(os.environ, {"RESTAURANT_TIMEZONE": "Not/AZone"}, clear=True):
            with self.assertRaises(Exception):
                restaurant_timezone()


class EnvFileTests(unittest.TestCase):
    def test_loads_values_without_overriding_existing_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text(
                'RESTAURANT_TEST_A=from-file\n'
                'RESTAURANT_TEST_B=from-file\n'
                'RESTAURANT_TEST_QUOTED="hello world"\n'
            )
            with mock.patch.dict(os.environ, {"RESTAURANT_TEST_B": "from-env"}, clear=True):
                load_env_file(env_file)
                self.assertEqual(os.environ["RESTAURANT_TEST_A"], "from-file")
                self.assertEqual(os.environ["RESTAURANT_TEST_B"], "from-env")
                self.assertEqual(os.environ["RESTAURANT_TEST_QUOTED"], "hello world")

    def test_missing_env_file_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            load_env_file(Path(tmp) / "missing.env")


class PathConfigTests(unittest.TestCase):
    def test_explicit_paths_win_and_env_is_required_otherwise(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(resolve_db_path(Path("/tmp/x.db")), "/tmp/x.db")
            self.assertEqual(resolve_upload_dir("/tmp/uploads"), Path("/tmp/uploads"))
            with self.assertRaises(RuntimeError):
                resolve_db_path()
            with self.assertRaises(RuntimeError):
                resolve_upload_dir()
        with mock.patch.dict(os.environ, {"DB_PATH": "data/x.db", "UPLOAD_DIR": "data/up"}, clear=True):
            self.assertEqual(resolve_db_path(), "data/x.db")
            self.assertEqual(resolve_upload_dir(), Path("data/up"))


class SecretConfigTests(unittest.TestCase):
    def test_resolve_secret_key_explicit_env_and_generated_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "restaurant.db")
            explicit = b"x" * 32
            with mock.patch.dict(os.environ, {"SECRET_KEY": "y" * 32}, clear=True):
                self.assertEqual(resolve_secret_key(explicit, db_path), explicit)
                self.assertEqual(resolve_secret_key(None, db_path), b"y" * 32)
                os.environ["SECRET_KEY"] = "short"
                with self.assertRaises(RuntimeError):
                    resolve_secret_key(None, db_path)
                os.environ["SECRET_KEY"] = "   "
                key = resolve_secret_key(None, db_path)
            self.assertEqual(len(key), 64)
            self.assertTrue((Path(tmp) / "secret.key").exists())
            with self.assertRaises(RuntimeError):
                resolve_secret_key(b"short", db_path)


class PublicUrlConfigTests(unittest.TestCase):
    def test_resolve_public_base_url_uses_env_and_explicit_override(self):
        with mock.patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://example.test/base/"}, clear=True):
            self.assertEqual(resolve_public_base_url(), "https://example.test/base")
            self.assertEqual(resolve_public_base_url(""), "")
            self.assertEqual(resolve_public_base_url("http://local.test/"), "http://local.test")


class AdminConfigTests(unittest.TestCase):
    def test_from_env_and_explicit_overrides(self):
        env = {
            "ADMIN_USERNAME": "owner@example.com",
            "ADMIN_PASSWORD": "envpass",
            "ADMIN_PATH": "/staff",
            "ADMIN_RESET_PASSWORD": "1",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            config = AdminConfig.from_env()
            self.assertEqual(config.username, "owner@example.com")
            self.assertEqual(config.password, "envpass")
            self.assertEqual(config.env_path, "/staff")
            self.assertTrue(config.reset_password)
            override = AdminConfig.from_env(username="explicit", password="pw")
            self.assertEqual(override.username, "explicit")
            self.assertEqual(override.password, "pw")
            self.assertEqual(override.env_path, "/staff")

    def test_legacy_path_fallback_and_reset_flag(self):
        with mock.patch.dict(os.environ, {"ADMIN_SECRET_PATH": "/legacy"}, clear=True):
            config = AdminConfig.from_env()
            self.assertEqual(config.env_path, "/legacy")
            self.assertFalse(config.reset_password)
        with mock.patch.dict(os.environ, {"ADMIN_PATH": "", "ADMIN_SECRET_PATH": "/legacy"}, clear=True):
            self.assertEqual(AdminConfig.from_env().env_path, "/legacy")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(AdminConfig.from_env().env_path)


class BotBlockerConfigTests(unittest.TestCase):
    def test_defaults_and_env_overrides(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            config = BotBlockerConfig.from_env()
            self.assertEqual((config.threshold, config.window_seconds, config.ban_seconds), (15, 300, 3600))
        env = {"BOT_404_THRESHOLD": "7", "BOT_404_WINDOW": "60", "BOT_404_BAN": "120"}
        with mock.patch.dict(os.environ, env, clear=True):
            config = BotBlockerConfig.from_env()
            self.assertEqual((config.threshold, config.window_seconds, config.ban_seconds), (7, 60, 120))
        with mock.patch.dict(os.environ, {"BOT_404_THRESHOLD": "bad"}, clear=True):
            with self.assertRaises(ValueError):
                BotBlockerConfig.from_env()


class ImageCleanupConfigTests(unittest.TestCase):
    def test_grace_seconds_defaults_and_validation(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(image_cleanup_grace_seconds(), 3600.0)
        with mock.patch.dict(os.environ, {"IMAGE_CLEANUP_GRACE_SECONDS": "0"}, clear=True):
            self.assertEqual(image_cleanup_grace_seconds(), 0.0)
        with mock.patch.dict(os.environ, {"IMAGE_CLEANUP_GRACE_SECONDS": "12.5"}, clear=True):
            self.assertEqual(image_cleanup_grace_seconds(), 12.5)
        for bad in ("bad", "-1", "nan", "inf"):
            with self.subTest(bad=bad), mock.patch.dict(
                os.environ, {"IMAGE_CLEANUP_GRACE_SECONDS": bad}, clear=True,
            ):
                self.assertEqual(image_cleanup_grace_seconds(), 3600.0)


if __name__ == "__main__":
    unittest.main()
