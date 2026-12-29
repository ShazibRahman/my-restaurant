import time
import unittest
from unittest import mock

from app.backend.security import BotBlocker


class BotBlockerTests(unittest.TestCase):
    def test_records_404s_and_bans_after_threshold(self):
        clock = {"now": 1000.0}
        blocker = BotBlocker(threshold=3, window_seconds=60, ban_seconds=120, clock=lambda: clock["now"])
        self.assertEqual(blocker.blocked_for("1.1.1.1"), 0)
        self.assertEqual(blocker.record_404("1.1.1.1"), 0)
        self.assertEqual(blocker.record_404("1.1.1.1"), 0)
        self.assertEqual(blocker.record_404("1.1.1.1"), 120)
        self.assertEqual(blocker.blocked_for("1.1.1.1"), 120)
        self.assertEqual(blocker.record_404("1.1.1.1"), 120)

    def test_window_expires_old_404s(self):
        clock = {"now": 1000.0}
        blocker = BotBlocker(threshold=2, window_seconds=60, ban_seconds=120, clock=lambda: clock["now"])
        self.assertEqual(blocker.record_404("1.1.1.1"), 0)
        clock["now"] = 1061.0
        self.assertEqual(blocker.record_404("1.1.1.1"), 0)
        self.assertEqual(blocker.blocked_for("1.1.1.1"), 0)

    def test_cap_entries_evicts_oldest(self):
        clock = {"now": 1000.0}
        blocker = BotBlocker(threshold=10, window_seconds=60, ban_seconds=120, max_entries=1, clock=lambda: clock["now"])
        blocker.record_404("1.1.1.1", now=1000.0)
        blocker.record_404("2.2.2.2", now=1001.0)
        self.assertEqual(blocker.blocked_for("1.1.1.1"), 0)
        self.assertEqual(blocker.blocked_for("2.2.2.2"), 0)

    def test_hard_cap_never_exceeds_max_entries(self):
        clock = {"now": 1000.0}
        blocker = BotBlocker(threshold=10, window_seconds=60, ban_seconds=120, max_entries=2, clock=lambda: clock["now"])
        blocker.record_404("1.1.1.1", now=1000.0)
        blocker.record_404("2.2.2.2", now=1001.0)
        blocker.record_404("3.3.3.3", now=1002.0)
        self.assertLessEqual(len(blocker._states), 2)
        self.assertEqual(blocker.blocked_for("1.1.1.1"), 0)

    def test_old_timestamps_do_not_reban_immediately_after_ban_expires(self):
        clock = {"now": 1000.0}
        blocker = BotBlocker(threshold=2, window_seconds=100, ban_seconds=10, clock=lambda: clock["now"])
        self.assertEqual(blocker.record_404("1.1.1.1", now=1000.0), 0)
        self.assertEqual(blocker.record_404("1.1.1.1", now=1001.0), 10)
        clock["now"] = 1011.0
        self.assertEqual(blocker.blocked_for("1.1.1.1"), 0)
        self.assertEqual(blocker.record_404("1.1.1.1", now=1011.0), 0)
        self.assertEqual(blocker.record_404("1.1.1.1", now=1012.0), 10)
