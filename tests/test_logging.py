import logging
import os
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from app.logging_config import create_file_handler, setup_logging
from app.web.log_paths import safe_log_path


class LoggingConfigTests(unittest.TestCase):
    def test_daily_file_handler_formats_writes_and_prunes_old_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_dir = Path(tmp)
            today = date.today()
            old = log_dir / f"app-{(today - timedelta(days=30)).isoformat()}.log"
            recent = log_dir / f"app-{(today - timedelta(days=1)).isoformat()}.log"
            old.write_text("old")
            recent.write_text("recent")
            handler = create_file_handler(tmp, level=logging.INFO, retention_days=15)
            log = logging.getLogger("restaurant.test_logging")
            old_handlers, old_level, old_propagate = log.handlers[:], log.level, log.propagate
            log.handlers = []
            log.setLevel(logging.INFO)
            log.propagate = False
            log.addHandler(handler)
            try:
                log.info("hello %s", "world")
                handler.flush()
                today_file = log_dir / f"app-{today.isoformat()}.log"
                text = today_file.read_text()
                self.assertRegex(
                    text,
                    r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} INFO restaurant\.test_logging hello world",
                )
                self.assertFalse(old.exists())
                self.assertTrue(recent.exists())
                self.assertEqual(Path(handler.baseFilename), today_file)
                self.assertEqual(os.stat(log_dir).st_mode & 0o777, 0o700)
                self.assertEqual(os.stat(today_file).st_mode & 0o777, 0o600)
            finally:
                log.removeHandler(handler)
                handler.close()
                log.handlers = old_handlers
                log.level = old_level
                log.propagate = old_propagate

    def test_password_reset_tokens_are_redacted_in_log_messages(self):
        from app.logging_redaction import RedactingFormatter
        formatter = RedactingFormatter("%(message)s")
        record = logging.LogRecord(
            "restaurant.test_logging", logging.INFO, __file__, 1,
            'GET /admin/reset-password?token=secret-token-123&x=1 HTTP/1.1',
            (), None,
        )
        formatted = formatter.format(record)
        self.assertNotIn("secret-token-123", formatted)
        self.assertIn("token=[redacted]", formatted)

    def test_password_reset_tokens_are_redacted_in_exception_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            handler = create_file_handler(tmp, level=logging.INFO, retention_days=15)
            log = logging.getLogger("restaurant.test_logging")
            old_handlers, old_level, old_propagate = log.handlers[:], log.level, log.propagate
            log.handlers = []
            log.setLevel(logging.INFO)
            log.propagate = False
            log.addHandler(handler)
            try:
                try:
                    raise RuntimeError("failed GET /reset?token=secret-token-456&x=1")
                except RuntimeError:
                    log.exception("send_failed")
                handler.flush()
                text = (Path(tmp) / f"app-{date.today().isoformat()}.log").read_text()
                self.assertNotIn("secret-token-456", text)
                self.assertIn("token=[redacted]", text)
            finally:
                log.removeHandler(handler)
                handler.close()
                log.handlers = old_handlers
                log.level = old_level
                log.propagate = old_propagate

    def test_safe_log_path_hides_admin_prefix_and_qr_token(self):
        request = SimpleNamespace(
            url=SimpleNamespace(path="/secret-staff/orders/1"),
            app=SimpleNamespace(state=SimpleNamespace(admin_path="/secret-staff")),
        )
        self.assertEqual(safe_log_path(request), "<admin>/orders/1")
        request.url.path = "/t/secret-qr-token"
        self.assertEqual(safe_log_path(request), "/t/<token>")
        request.url.path = "/orders"
        self.assertEqual(safe_log_path(request), "/orders")
        bare = SimpleNamespace(url=SimpleNamespace(path="/orders"))
        self.assertEqual(safe_log_path(bare), "/orders")

    def test_setup_logging_is_idempotent_and_captures_uvicorn(self):
        names = ("", "uvicorn", "uvicorn.error", "uvicorn.access")
        snapshots = {}
        for name in names:
            log = logging.getLogger(name)
            snapshots[name] = (log.handlers[:], log.level, log.propagate, log.disabled)
        with tempfile.TemporaryDirectory() as tmp:
            try:
                console = logging.StreamHandler()
                logging.getLogger("uvicorn").addHandler(console)
                path = setup_logging(tmp, level=logging.INFO, retention_days=15)
                setup_logging(tmp, level=logging.INFO, retention_days=15)
                for name in ("", "uvicorn"):
                    marked = [
                        h for h in logging.getLogger(name).handlers
                        if getattr(h, "_my_restaurant_log", False)
                    ]
                    self.assertEqual(len(marked), 1, name)
                access = logging.getLogger("uvicorn.access")
                self.assertTrue(access.disabled)
                self.assertFalse([
                    h for h in access.handlers
                    if getattr(h, "_my_restaurant_log", False)
                ])
                self.assertNotIn(console, logging.getLogger("uvicorn").handlers)
                self.assertFalse(logging.getLogger("uvicorn").propagate)
                self.assertFalse(access.propagate)
                logging.getLogger("restaurant.test_setup").info("app line")
                logging.getLogger("uvicorn.error").info("error line")
                access.info("access line")
                for name in names:
                    for handler in logging.getLogger(name).handlers:
                        handler.flush()
                text = Path(path).read_text()
                self.assertIn("restaurant.test_setup app line", text)
                self.assertIn("uvicorn.error error line", text)
                self.assertNotIn("access line", text)
                self.assertEqual(text.count("uvicorn.error error line"), 1)
                self.assertTrue(re.search(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} ", text, re.M))
            finally:
                for name in names:
                    log = logging.getLogger(name)
                    for handler in list(log.handlers):
                        if getattr(handler, "_my_restaurant_log", False):
                            log.removeHandler(handler)
                            handler.close()
                        elif handler is console:
                            log.removeHandler(handler)
                    log.handlers[:] = snapshots[name][0]
                    log.setLevel(snapshots[name][1])
                    log.propagate = snapshots[name][2]
                    log.disabled = snapshots[name][3]
