import threading
import unittest

from app.backend.security import InMemoryResetCooldown


class InMemoryResetCooldownTests(unittest.TestCase):
    def test_exact_expiry_boundary_and_ceiling(self):
        now = [1000.0]
        cooldown = InMemoryResetCooldown(ttl_seconds=120, clock=lambda: now[0])
        self.assertEqual(cooldown.remaining("k"), 0)
        self.assertEqual(cooldown.try_start("k"), 0)
        self.assertEqual(cooldown.remaining("k"), 120)
        self.assertEqual(cooldown.try_start("k"), 120)
        now[0] = 1059.5
        self.assertEqual(cooldown.remaining("k"), 61)
        now[0] = 1120.0
        self.assertEqual(cooldown.remaining("k"), 0)
        self.assertEqual(cooldown.try_start("k"), 0)

    def test_cap_evicts_oldest_and_clear_removes_key(self):
        now = [1000.0]
        cooldown = InMemoryResetCooldown(ttl_seconds=120, max_entries=2, clock=lambda: now[0])
        self.assertEqual(cooldown.try_start("a"), 0)
        now[0] += 1
        self.assertEqual(cooldown.try_start("b"), 0)
        now[0] += 1
        self.assertEqual(cooldown.try_start("c"), 0)
        self.assertEqual(cooldown.remaining("a"), 0)
        self.assertGreater(cooldown.remaining("b"), 0)
        cooldown.clear("b")
        self.assertEqual(cooldown.remaining("b"), 0)

    def test_try_start_is_atomic_under_concurrency(self):
        cooldown = InMemoryResetCooldown(ttl_seconds=120)
        barrier = threading.Barrier(8)
        results = []
        lock = threading.Lock()

        def worker():
            barrier.wait(timeout=5)
            value = cooldown.try_start("same")
            with lock:
                results.append(value)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
        self.assertEqual(results.count(0), 1)
        self.assertEqual(len(results), 8)
