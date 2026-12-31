"""Stable, non-identifying Redis keys for shared rate-limit state."""

import base64
import hashlib
import hmac


class RedisKeyHasher:
    def __init__(self, prefix: str, secret_key: bytes):
        if not prefix.strip():
            raise ValueError("Redis rate-limit prefix must not be blank.")
        if not secret_key:
            raise ValueError("Redis rate-limit key hashing requires SECRET_KEY.")
        self.prefix = prefix.strip()
        self._secret = bytes(secret_key)

    def key(self, namespace: str, logical_key: str) -> str:
        digest = hmac.new(self._secret, logical_key.encode("utf-8"), hashlib.sha256).digest()[:16]
        tag = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
        return f"{self.prefix}{namespace}:{tag}"
