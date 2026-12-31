import os
import threading
import unittest
from datetime import datetime
from unittest import mock

from app.backend.scheduler import Scheduler, parse_cron, scheduled, seconds_until_cron


class FakeLock:
    def __init__(self, acquired=True):
        self.acquired = acquired
        self.calls = []

    def acquire(self, name):
        self.calls.append(("acquire", name))
        return self.acquired

    def release(self, name):
        self.calls.append(("release", name))


class SchedulerTests(unittest.TestCase):
    def test_decorator_requires_one_valid_schedule(self):
        for kwargs in (
            {},
            {"cron": "* * * * *", "fixed_rate": 5},
            {"cron": "* * * * *", "cron_env": "TEST_CRON"},
            {"fixed_rate": 0},
            {"fixed_delay": -1},
            {"fixed_rate": 5, "initial_delay": -1},
            {"fixed_rate": True},
            {"cron": "* * *"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                scheduled(**kwargs)

    def test_parse_and_seconds_until_cron(self):
        self.assertEqual(parse_cron(" 0 3 * * * "), "0 3 * * *")
        with self.assertRaises(ValueError):
            parse_cron("bad cron")
        now = datetime(2026, 12, 29, 2, 0, 0)
        self.assertEqual(seconds_until_cron("0 3 * * *", now), 3600)

    def test_cron_now_uses_configured_timezone_for_naive_clock(self):
        from zoneinfo import ZoneInfo
        from app.backend.scheduler import Scheduler

        tz = ZoneInfo("Asia/Kolkata")
        sched = Scheduler(object(), tz=tz, now=lambda: datetime(2026, 1, 1, 2, 30, 0))
        current = sched._current_now()
        self.assertEqual(current.tzinfo, tz)
        self.assertEqual(current.hour, 2)
        aware = Scheduler(
            object(), tz=tz, now=lambda: datetime(2026, 1, 1, 21, 30, tzinfo=ZoneInfo("UTC")),
        )._current_now()
        self.assertEqual(str(aware.tzinfo), "UTC")

    def test_fixed_delay_runs_repeatedly_with_app_and_stops(self):
        calls = []
        done = threading.Event()
        app = object()

        @scheduled(fixed_delay=0.01)
        def job(received):
            calls.append(received)
            if len(calls) >= 2:
                done.set()

        sched = Scheduler(app, jobs=[job])
        self.assertIs(sched.start(), sched)
        first_threads = sched.threads
        self.assertIs(sched.start(), sched)
        self.assertEqual(sched.threads, first_threads)
        self.assertTrue(done.wait(1.0))
        sched.stop()
        self.assertGreaterEqual(len(calls), 2)
        self.assertTrue(all(received is app for received in calls))
        self.assertEqual(sched.threads, [])

    def test_fixed_rate_continues_after_job_error(self):
        calls = []
        done = threading.Event()

        @scheduled(fixed_rate=0.01)
        def job(_app):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            if len(calls) >= 3:
                done.set()

        sched = Scheduler(object(), jobs=[job])
        with self.assertLogs("restaurant.scheduler", level="WARNING") as logs:
            sched.start()
            self.assertTrue(done.wait(1.0))
            sched.stop()
        self.assertGreaterEqual(len(calls), 3)
        output = "\n".join(logs.output)
        self.assertTrue(any("scheduled_job_failed" in line for line in logs.output))
        self.assertIn("RuntimeError: boom", output)
        self.assertIn("Traceback", output)

    def test_scheduler_logs_started_and_stopped(self):
        @scheduled(fixed_delay=0.01, pass_app=False)
        def job():
            pass

        sched = Scheduler(object(), jobs=[job])
        with self.assertLogs("restaurant.scheduler", level="INFO") as logs:
            sched.start()
            sched.stop()
        output = "\n".join(logs.output)
        self.assertIn("scheduler_started jobs=1", output)
        self.assertIn("scheduler_stopped", output)

    @mock.patch("app.backend.scheduler.seconds_until_cron", return_value=0)
    def test_cron_job_runs_until_stopped(self, _mock_seconds):
        calls = []
        done = threading.Event()

        @scheduled(cron="0 3 * * *", name="nightly")
        def job(_app):
            calls.append(1)
            if len(calls) >= 2:
                done.set()

        sched = Scheduler(object(), jobs=[job])
        sched.start()
        self.assertTrue(done.wait(1.0))
        sched.stop()
        self.assertGreaterEqual(len(calls), 2)


    def test_missing_or_blank_cron_env_raises_at_start(self):
        @scheduled(cron_env="TEST_REQUIRED_CRON")
        def job(_app):
            raise AssertionError("must not run")

        for value in (None, "   "):
            with self.subTest(value=value):
                env = {} if value is None else {"TEST_REQUIRED_CRON": value}
                with mock.patch.dict(os.environ, env, clear=False):
                    if value is None:
                        os.environ.pop("TEST_REQUIRED_CRON", None)
                    sched = Scheduler(object(), jobs=[job])
                    with self.assertRaises(ValueError):
                        sched.start()
                    self.assertEqual(sched.threads, [])
                    sched.stop()

    def test_scheduler_locks_job_with_job_name_and_releases_after_error(self):
        calls = []
        done = threading.Event()

        @scheduled(fixed_delay=0.01, name="nightly")
        def job(_app):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("boom")
            if len(calls) >= 2:
                done.set()

        lock = FakeLock()
        sched = Scheduler(object(), jobs=[job], lock=lock)
        with self.assertLogs("restaurant.scheduler", level="WARNING"):
            sched.start()
            self.assertTrue(done.wait(1.0))
            sched.stop()
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(lock.calls.count(("acquire", "nightly")), lock.calls.count(("release", "nightly")))
        self.assertIn(("acquire", "nightly"), lock.calls)
        self.assertIn(("release", "nightly"), lock.calls)

    def test_scheduler_skips_job_when_lock_is_held(self):
        called = []

        @scheduled(fixed_delay=0.01, name="nightly")
        def job(_app):
            called.append(1)

        lock = FakeLock(acquired=False)
        sched = Scheduler(object(), jobs=[job], lock=lock)
        with self.assertLogs("restaurant.scheduler", level="INFO") as logs:
            sched.start()
            sched.stop()
        self.assertEqual(called, [])
        self.assertEqual(lock.calls, [("acquire", "nightly")])
        self.assertTrue(any("scheduled_job_skipped" in line for line in logs.output))

    def test_invalid_cron_and_disabled_jobs_are_skipped(self):
        called = []

        @scheduled(cron_env="TEST_SCHEDULER_CRON")
        def bad_cron(_app):
            called.append("bad")

        @scheduled(fixed_rate=0.01, enabled=False)
        def disabled(_app):
            called.append("disabled")

        @scheduled(fixed_rate=0.01, enabled_env="TEST_SCHEDULER_ENABLED")
        def env_disabled(_app):
            called.append("env")

        env = {"TEST_SCHEDULER_CRON": "bad cron", "TEST_SCHEDULER_ENABLED": "false"}
        with mock.patch.dict(os.environ, env, clear=False):
            sched = Scheduler(object(), jobs=[bad_cron, disabled, env_disabled])
            with self.assertLogs("restaurant.scheduler", level="INFO"):
                sched.start()
                self.assertEqual(sched.threads, [])
                sched.stop()
        self.assertEqual(called, [])

    def test_pass_app_false_runs_without_argument(self):
        done = threading.Event()
        calls = []

        @scheduled(fixed_delay=0.01, pass_app=False)
        def job():
            calls.append(1)
            done.set()

        sched = Scheduler(object(), jobs=[job])
        sched.start()
        try:
            self.assertTrue(done.wait(1.0))
        finally:
            sched.stop()
        self.assertGreaterEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
