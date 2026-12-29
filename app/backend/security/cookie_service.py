"""HMAC-signed cookie encoding/decoding."""

import base64
import hashlib
import hmac
import json
import time


class CookieService:
    CUST_COOKIE_NAME = "cust_session"
    ADMIN_COOKIE_NAME = "adm_session"

    @staticmethod
    def _b64encode(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    @staticmethod
    def _b64decode(text: str) -> bytes:
        padded = text + "=" * (-len(text) % 4)
        return base64.b64decode(padded.encode("ascii"), altchars=b"-_", validate=True)

    @classmethod
    def make_cookie(cls, fields: dict, secret: bytes, purpose: str, max_age: int) -> str:
        payload = dict(fields, exp=int(time.time()) + max_age)
        encoded = cls._b64encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
        digest = hmac.new(secret, purpose.encode("utf-8") + b"." + encoded.encode("ascii"), hashlib.sha256).digest()
        return f"{encoded}.{cls._b64encode(digest)}"

    @classmethod
    def read_cookie(cls, value: str | None, secret: bytes, purpose: str) -> dict | None:
        if not isinstance(value, str) or value.count(".") != 1:
            return None
        encoded, encoded_sig = value.split(".")
        if not encoded or not encoded_sig:
            return None
        try:
            expected_sig = hmac.new(
                secret, purpose.encode("utf-8") + b"." + encoded.encode("ascii"), hashlib.sha256
            ).digest()
            if not hmac.compare_digest(cls._b64decode(encoded_sig), expected_sig):
                return None
            payload = json.loads(cls._b64decode(encoded).decode("utf-8"))
        except Exception:
            return None
        if not isinstance(payload, dict):
            return None
        exp = payload.get("exp")
        if type(exp) is not int or exp <= int(time.time()):
            return None
        return payload
