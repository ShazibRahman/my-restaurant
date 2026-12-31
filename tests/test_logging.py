import logging
import os
import re
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

from app.logging_config import create_file_handler, setup_logging
from app.logging_filters import AccessLogSkipFilter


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
            "uvicorn.access", logging.INFO, __file__, 1,
            'GET /admin/reset-password?token=secret-token-123&x=1 HTTP/1.1',
            (), None,
        )
        formatted = formatter.format(record)
        self.assertNotIn("secret-token-123", formatted)
        self.assertIn("token=[redacted]", formatted)

    def test_access_log_skip_filter_suppresses_only_successes(self):
        filt = AccessLogSkipFilter(["https://restaurant.example.com/orders/live", "/custom/poll"])

        def record(path, status, name="uvicorn.access"):
            return logging.LogRecord(
                name, logging.INFO, __file__, 1,
                '%s - "%s %s HTTP/%s" %d',
                ("127.0.0.1:1", "GET", path, "1.1", status), None,
            )

        self.assertFalse(filt.filter(record("/staff-abc/orders/live", 200)))
        self.assertFalse(filt.filter(record("/staff-abc/orders/live?x=1", 304)))
        self.assertFalse(filt.filter(record("/custom/poll", 200)))
        for status in (400, 403, 404, 429, 500):
            self.assertTrue(filt.filter(record("/staff-abc/orders/live", status)))
        self.assertTrue(filt.filter(record("/staff-abc/orders", 200)))
        self.assertTrue(filt.filter(record("/custom/poll", 500)))
        self.assertTrue(filt.filter(record("/staff-abc/orders/live", 200, name="restaurant.orders")))

    def test_setup_logging_configures_access_log_skip_paths(self):
        names = ("", "uvicorn", "uvicorn.access")
        snapshots = {name: (logging.getLogger(name).handlers[:], logging.getLogger(name).level,
                            logging.getLogger(name).propagate) for name in names}
        formats = (
            '["https://restaurant.example.com/orders/live", "/custom/poll"]',
            "https://restaurant.example.com/orders/live, /custom/poll",
        )
        with tempfile.TemporaryDirectory() as tmp:
            try:
                for raw in formats:
                    with mock.patch.dict(os.environ, {"ACCESS_LOG_SKIP_URLS": raw}):
                        setup_logging(tmp, level=logging.INFO, retention_days=15)
                    handler = next(
                        h for h in logging.getLogger("uvicorn.access").handlers
                        if getattr(h, "_my_restaurant_log", False)
                    )
                    skip_filters = [f for f in handler.filters if isinstance(f, AccessLogSkipFilter)]
                    self.assertEqual(len(skip_filters), 1)
                    self.assertEqual(skip_filters[0].skip_paths, ("/orders/live", "/custom/poll"))
            finally:
                for name in names:
                    log = logging.getLogger(name)
                    for handler in list(log.handlers):
                        if getattr(handler, "_my_restaurant_log", False):
                            log.removeHandler(handler)
                            handler.close()
                    log.handlers[:] = snapshots[name][0]
                    log.setLevel(snapshots[name][1])
                    log.propagate = snapshots[name][2]

    def test_setup_logging_is_idempotent_and_captures_uvicorn(self):
        names = ("", "uvicorn", "uvicorn.error", "uvicorn.access")
        snapshots = {}
        for name in names:
            log = logging.getLogger(name)
            snapshots[name] = (log.handlers[:], log.level, log.propagate)
        with tempfile.TemporaryDirectory() as tmp:
            try:
                console = logging.StreamHandler()
                logging.getLogger("uvicorn").addHandler(console)
                path = setup_logging(tmp, level=logging.INFO, retention_days=15)
                setup_logging(tmp, level=logging.INFO, retention_days=15)
                for name in ("", "uvicorn", "uvicorn.access"):
                    marked = [
                        h for h in logging.getLogger(name).handlers
                        if getattr(h, "_my_restaurant_log", False)
                    ]
                    self.assertEqual(len(marked), 1, name)
                self.assertNotIn(console, logging.getLogger("uvicorn").handlers)
                self.assertFalse(logging.getLogger("uvicorn").propagate)
                self.assertFalse(logging.getLogger("uvicorn.access").propagate)
                logging.getLogger("restaurant.test_setup").info("app line")
                logging.getLogger("uvicorn.error").info("error line")
                logging.getLogger("uvicorn.access").info("access line")
                for name in names:
                    for handler in logging.getLogger(name).handlers:
                        handler.flush()
                text = Path(path).read_text()
                self.assertIn("restaurant.test_setup app line", text)
                self.assertIn("uvicorn.error error line", text)
                self.assertIn("uvicorn.access access line", text)
                self.assertEqual(text.count("uvicorn.error error line"), 1)
                self.assertTrue(re.search(r"^\d{4}-\d{2}-\d{2} ", text, re.M))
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
