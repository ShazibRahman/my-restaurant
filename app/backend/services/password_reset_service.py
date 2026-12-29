import hashlib
import secrets
import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..exceptions import DomainValidationError
from ..models import AdminPasswordReset, MAX_ID
from ..repositories import AdminPasswordResetRepository, AdminUserRepository
from ..schemas import AdminUserOut
from ..schemas._validators import is_email
from ..security import PasswordHasher

RESET_TTL_SECONDS = 30 * 60


class PasswordResetService:
    _hasher = PasswordHasher()

    def __init__(self, session: Session, *, clock: Callable[[], float] | None = None):
        self.session = session
        self.users = AdminUserRepository(session)
        self.tokens = AdminPasswordResetRepository(session)
        self._clock = clock or time.time

    def _now(self) -> int:
        return int(self._clock())

    @staticmethod
    def _hash(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @staticmethod
    def _dto(user) -> AdminUserOut:
        return AdminUserOut(
            id=user.id, username=user.username, session_version=user.session_version,
            last_login_at=user.last_login_at,
        )

    def create_reset(self, email: str) -> tuple[AdminUserOut, str] | None:
        if not isinstance(email, str):
            return None
        clean = email.strip().lower()
        if not is_email(clean):
            return None
        with immediate_begin(self.session):
            user = self.users.get_by_username(clean)
            if user is None or not user.is_active:
                return None
            now = self._now()
            self.tokens.delete_expired_for_user(user.id, now)
            raw_token = secrets.token_urlsafe(32)
            self.tokens.add(AdminPasswordReset(
                admin_user_id=user.id,
                token_hash=self._hash(raw_token),
                created_at=now,
                expires_at=now + RESET_TTL_SECONDS,
            ))
            return self._dto(user), raw_token

    def delete_reset(self, raw_token: str) -> None:
        if not isinstance(raw_token, str) or not raw_token:
            return
        with immediate_begin(self.session):
            self.tokens.delete_by_hash(self._hash(raw_token))

    def validate_token(self, raw_token: str) -> bool:
        if not isinstance(raw_token, str) or not raw_token:
            return False
        with self.session.begin():
            row = self.tokens.get_by_hash(self._hash(raw_token))
            if row is None or row.expires_at <= self._now():
                return False
            user = self.users.get_by_id(row.admin_user_id)
            return user is not None and user.is_active

    def reset_password(self, raw_token: str, new_password: str) -> AdminUserOut:
        if not isinstance(raw_token, str) or not raw_token:
            raise DomainValidationError("This reset link is invalid or has expired.")
        try:
            self._hasher.validate_policy(new_password)
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from None
        new_hash = self._hasher.hash(new_password)
        with immediate_begin(self.session):
            now = self._now()
            row = self.tokens.get_by_hash(self._hash(raw_token))
            if row is None or row.expires_at <= now:
                raise DomainValidationError("This reset link is invalid or has expired.")
            if type(row.admin_user_id) is not int or not (1 <= row.admin_user_id <= MAX_ID):
                raise DomainValidationError("This reset link is invalid or has expired.")
            user = self.users.get_by_id(row.admin_user_id)
            if user is None or not user.is_active:
                raise DomainValidationError("This reset link is invalid or has expired.")
            user.password_hash = new_hash
            user.session_version = user.session_version + 1
            self.tokens.delete_for_user(user.id)
            self.session.flush()
            return self._dto(user)
