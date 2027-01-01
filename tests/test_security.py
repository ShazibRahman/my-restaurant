import threading
import unittest

import tests.helpers as helpers

from app.backend.security import LoginThrottle, PasswordHasher, RequestBodyLimitMiddleware, RequestLimiter


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class PasswordHasherTests(unittest.TestCase):
    def test_argon2id_hash_and_verify(self):
        ph = PasswordHasher()
        hashed = ph.hash("correct horse battery")
        self.assertTrue(hashed.startswith("$argon2id$"))
        self.assertNotIn("correct horse battery", hashed)
        self.assertTrue(ph.verify(hashed, "correct horse battery"))
        self.assertFalse(ph.verify(hashed, "wrong"))
        self.assertFalse(ph.verify("not-a-hash", "whatever"))
        self.assertFalse(ph.verify(hashed, "x" * 129))
        self.assertNotEqual(ph.hash("x" * 8), ph.hash("x" * 8))

    def test_password_policy(self):
        PasswordHasher.validate_policy("longenough1")
        for bad in ("", "short", "x" * 129):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                PasswordHasher.validate_policy(bad)


class LoginThrottleTests(unittest.TestCase):
    def test_locks_after_max_attempts_and_unlocks_after_lock_window(self):
        clock = FakeClock()
        throttle = LoginThrottle(max_attempts=5, window_seconds=600, lock_seconds=300, clock=clock)
        for i in range(4):
            throttle.record_failure("admin")
            self.assertEqual(throttle.locked_for("admin"), 0, i)
        throttle.record_failure("admin")
        self.assertGreater(throttle.locked_for("admin"), 0)
        # another username unaffected
        self.assertEqual(throttle.locked_for("other"), 0)
        clock.advance(301)
        self.assertEqual(throttle.locked_for("admin"), 0)
        throttle.record_failure("admin")
        throttle.record_success("admin")
        self.assertEqual(throttle.locked_for("admin"), 0)
        for _ in range(5):
            throttle.record_failure("admin")
        throttle.record_success("admin")
        self.assertEqual(throttle.locked_for("admin"), 0)

    def test_window_resets_old_failures(self):
        clock = FakeClock()
        throttle = LoginThrottle(max_attempts=5, window_seconds=60, lock_seconds=300, clock=clock)
        for _ in range(4):
            throttle.record_failure("admin")
        clock.advance(61)
        throttle.record_failure("admin")
        self.assertEqual(throttle.locked_for("admin"), 0)

    def test_prunes_expired_entries_and_caps_state_count(self):
        clock = FakeClock()
        throttle = LoginThrottle(max_attempts=5, window_seconds=60, lock_seconds=30,
                                 max_entries=3, clock=clock)
        for i in range(5):
            throttle.record_failure(f"user-{i}")
        self.assertLessEqual(len(throttle._store), 3)
        clock.advance(61)
        self.assertEqual(throttle.locked_for("new-user"), 0)
        self.assertEqual(len(throttle._store), 0)


class RequestLimiterTests(unittest.TestCase):
    def test_prunes_expired_every_check_and_caps_bucket_count(self):
        clock = FakeClock()
        limiter = RequestLimiter(window_seconds=60, clock=clock)
        for i in range(10_005):
            limiter.check(f"ip-{i}")
        self.assertLessEqual(len(limiter._store), 10_000)
        clock.advance(61)
        limiter.check("fresh")
        self.assertEqual(len(limiter._store), 1)


class ThreadSafetyTests(unittest.TestCase):
    def test_request_limiter_under_concurrency_never_exceeds_limit(self):
        limiter = RequestLimiter(limit=50, write_limit=50, window_seconds=60)
        allowed = []
        results_lock = threading.Lock()
        barrier = threading.Barrier(20)

        def worker():
            barrier.wait(timeout=5)
            local = 0
            for _ in range(5):
                if limiter.check("ip", is_write=False) == 0:
                    local += 1
            with results_lock:
                allowed.append(local)

        threads = [threading.Thread(target=worker) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
            self.assertFalse(t.is_alive())
        self.assertEqual(sum(allowed), 50)

    def test_login_throttle_concurrent_failures_lock_safely(self):
        throttle = LoginThrottle(max_attempts=5, window_seconds=600, lock_seconds=300)
        barrier = threading.Barrier(12)

        def worker():
            barrier.wait(timeout=5)
            throttle.record_failure("admin")

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
            self.assertFalse(t.is_alive())
        self.assertGreater(throttle.locked_for("admin"), 0)

    def test_pdf_font_registration_and_rendering_are_thread_safe(self):
        from app.backend.media import ReceiptPdfService
        from app.backend.schemas import OrderLineOut, ReceiptOut, SettingsOut

        receipt = ReceiptOut(
            order_id=99, table_name="Table 1", status="served", created_at=1798000000,
            lines=[OrderLineOut(item_id=1, name="Biryani", unit_price_cents=25000, qty=1, line_total_cents=25000)],
            total_cents=25000,
        )
        settings = SettingsOut(currency_code="INR", currency_symbol="₹")
        outputs = []
        errors = []
        lock = threading.Lock()
        barrier = threading.Barrier(8)

        def worker():
            barrier.wait(timeout=5)
            try:
                pdf = ReceiptPdfService.order_pdf(receipt, settings)
                with lock:
                    outputs.append(pdf)
            except Exception as exc:
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
            self.assertFalse(t.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(outputs), 8)
        self.assertTrue(all(pdf.startswith(b"%PDF-") for pdf in outputs))


class RequestBodyLimitMiddlewareTests(unittest.TestCase):
    def _client(self, max_bytes=10):
        from starlette.applications import Starlette
        from starlette.responses import PlainTextResponse
        from starlette.routing import Route
        from starlette.testclient import TestClient

        async def echo(request):
            await request.body()
            return PlainTextResponse("ok")

        app = Starlette(routes=[Route("/", echo, methods=["POST"])])
        app.add_middleware(RequestBodyLimitMiddleware, max_bytes=max_bytes)
        return helpers.test_client(app)

    def test_rejects_oversized_body(self):
        client = self._client(10)
        response = client.post("/", content=b"x" * 11)
        self.assertEqual(response.status_code, 413)

    def test_allows_body_at_limit(self):
        client = self._client(10)
        response = client.post("/", content=b"x" * 10)
        self.assertEqual(response.status_code, 200)

    def test_rejects_chunked_oversized_body(self):
        client = self._client(10)
        response = client.post("/", content=(b"x" * 6 for _ in range(2)))
        self.assertEqual(response.status_code, 413)

    def test_negative_content_length_still_enforces_actual_bytes(self):
        client = self._client(10)
        response = client.post("/", content=b"x" * 11, headers={"Content-Length": "-1"})
        self.assertEqual(response.status_code, 413)

    def test_many_small_chunks_replay_in_order(self):
        from starlette.applications import Starlette
        from starlette.responses import PlainTextResponse
        from starlette.routing import Route
        from starlette.testclient import TestClient

        async def echo(request):
            return PlainTextResponse((await request.body()).decode("ascii"))

        app = Starlette(routes=[Route("/", echo, methods=["POST"])])
        app.add_middleware(RequestBodyLimitMiddleware, max_bytes=10_000)
        client = helpers.test_client(app)
        chunks = [str(i % 10).encode("ascii") for i in range(3_000)]
        response = client.post("/", content=iter(chunks))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, "".join(str(i % 10) for i in range(3_000)))


if __name__ == "__main__":
    unittest.main()
