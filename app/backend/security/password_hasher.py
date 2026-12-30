"""Argon2id password hashing and credential policy."""

from argon2 import PasswordHasher as Argon2PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError


class PasswordHasher:
    """Argon2id hashing with a simple length policy."""

    MIN_LENGTH = 8
    MAX_LENGTH = 128

    def __init__(self):
        self._argon2 = Argon2PasswordHasher()

    def hash(self, plain: str) -> str:
        return self._argon2.hash(plain)

    def verify(self, hashed: str, plain: str) -> bool:
        if (not isinstance(hashed, str) or not isinstance(plain, str) or not hashed or not plain
                or len(plain) > self.MAX_LENGTH):
            return False
        try:
            return self._argon2.verify(hashed, plain)
        except (VerifyMismatchError, VerificationError, InvalidHashError):
            return False

    def needs_rehash(self, hashed: str) -> bool:
        try:
            return self._argon2.check_needs_rehash(hashed)
        except Exception:
            return False

    @classmethod
    def validate_policy(cls, plain: str) -> None:
        if not isinstance(plain, str) or len(plain) < cls.MIN_LENGTH:
            raise ValueError(f"Credential must be at least {cls.MIN_LENGTH} characters.")
        if len(plain) > cls.MAX_LENGTH:
            raise ValueError(f"Credential must be at most {cls.MAX_LENGTH} characters.")
