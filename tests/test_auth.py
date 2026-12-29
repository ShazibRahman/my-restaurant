import base64
import hashlib
import hmac
import time
import unittest

from app.backend.security import CookieService


class AuthTests(unittest.TestCase):
    SECRET = b"0123456789abcdef0123456789abcdef"

    def test_roundtrip_preserves_fields_and_expiry(self):
        raw = CookieService.make_cookie({"sid": "a" * 32, "tid": 3, "gen": 2}, self.SECRET, "cust", 3600)
        self.assertEqual(raw.count("."), 1)
        out = CookieService.read_cookie(raw, self.SECRET, "cust")
        self.assertIsNotNone(out)
        self.assertEqual(out["sid"], "a" * 32)
        self.assertEqual(out["tid"], 3)
        self.assertEqual(out["gen"], 2)
        self.assertAlmostEqual(out["exp"], int(time.time()) + 3600, delta=2)

    def test_tampered_payload_or_signature_rejected(self):
        raw = CookieService.make_cookie({"tid": 3, "gen": 1}, self.SECRET, "cust", 3600)
        a, b = raw.split(".")
        bad_a = ("A" if a[0] != "A" else "B") + a[1:]
        mid = len(b) // 2
        bad_b = b[:mid] + ("A" if b[mid] != "A" else "B") + b[mid + 1:]
        for candidate in (bad_a + "." + b, a + "." + bad_b, bad_a + "." + bad_b):
            self.assertIsNone(CookieService.read_cookie(candidate, self.SECRET, "cust"))

    def test_purpose_and_secret_separation(self):
        raw = CookieService.make_cookie({"x": 1}, self.SECRET, "cust", 3600)
        self.assertIsNone(CookieService.read_cookie(raw, self.SECRET, "adm"))
        self.assertIsNone(CookieService.read_cookie(raw, b"different-secret", "cust"))
        adm = CookieService.make_cookie({}, self.SECRET, "adm", 3600)
        self.assertIsNotNone(CookieService.read_cookie(adm, self.SECRET, "adm"))
        self.assertIsNone(CookieService.read_cookie(adm, self.SECRET, "cust"))

    def test_expired_and_malformed_values_return_none(self):
        self.assertIsNone(CookieService.read_cookie(CookieService.make_cookie({}, self.SECRET, "adm", -5), self.SECRET, "adm"))
        non_dict_payload = base64.urlsafe_b64encode(b"[1,2,3]").decode().rstrip("=")
        sig = base64.urlsafe_b64encode(
            hmac.new(self.SECRET, b"adm." + non_dict_payload.encode(), hashlib.sha256).digest()
        ).decode().rstrip("=")
        for bad in (None, "", "abc", "a.b.c", ".abc", "abc.", "!!!.@@@", non_dict_payload + "." + sig):
            with self.subTest(bad=bad):
                self.assertIsNone(CookieService.read_cookie(bad, self.SECRET, "adm"))



if __name__ == "__main__":
    unittest.main()
