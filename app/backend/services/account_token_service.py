"""One-use account activation/reset tokens."""

import hashlib
import secrets
import time

from sqlalchemy.orm import Session

from ..config.account_tokens import AccountTokenConfig
from ..database import immediate_begin
from ..exceptions import DomainValidationError
from ..models import AdminPasswordReset, AdminUser, MAX_ID
from ..repositories import AdminPasswordResetRepository, AdminUserRepository
from ..schemas import AdminUserOut
from ..schemas._validators import is_email
from ..security import PasswordHasher
from .audit_service import AuditService

PURPOSE_ACTIVATION = "activation"
PURPOSE_RESET = "reset"
PURPOSES = (PURPOSE_ACTIVATION, PURPOSE_RESET)


def purpose_for_password_state(password_initialized_at: int | None) -> str:
    return PURPOSE_RESET if password_initialized_at is not None else PURPOSE_ACTIVATION


class AccountTokenService:
    _hasher = PasswordHasher()

    def __init__(self, session: Session, *, config: AccountTokenConfig, clock=time.time):
        self.session = session
        self.config = config
        self.users = AdminUserRepository(session)
        self.tokens = AdminPasswordResetRepository(session)
        self._clock = clock

    def _now(self) -> int:
        return int(self._clock())

    @staticmethod
    def _hash(raw_token: str) -> str:
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @staticmethod
    def _dto(user: AdminUser) -> AdminUserOut:
        return AdminUserOut(
            id=user.id, name=user.name, username=user.username,
            is_super_admin=user.is_super_admin, role_id=user.role_id,
            session_version=user.session_version, last_login_at=user.last_login_at,
        )

    def issue(self, user: AdminUser, purpose: str, now: int | None = None) -> str:
        if purpose not in PURPOSES:
            raise DomainValidationError("Invalid token purpose.")
        now = self._now() if now is None else int(now)
        self.tokens.delete_for_user(user.id)
        raw_token = secrets.token_urlsafe(32)
        self.tokens.add(AdminPasswordReset(
            admin_user_id=user.id,
            token_hash=self._hash(raw_token),
            purpose=purpose,
            created_at=now,
            expires_at=now + self.config.ttl_seconds(purpose),
        ))
        return raw_token

    def delete_all(self, user_id: int) -> None:
        self.tokens.delete_for_user(user_id)

    def create_super_admin_reset(self, email: str, *, client_ip: str | None = None,
                                 user_agent: str | None = None) -> tuple[AdminUserOut, str] | None:
        if not isinstance(email, str):
            return None
        clean = email.strip().lower()
        if not is_email(clean):
            return None
        with immediate_begin(self.session):
            user = self.users.get_by_username(clean)
            if (user is None or not user.is_active or user.deleted_at is not None
                    or not user.is_super_admin or user.password_initialized_at is None):
                return None
            now = self._now()
            raw_token = self.issue(user, PURPOSE_RESET, now)
            dto = self._dto(user)
            AuditService(self.session).record(
                dto, "user_password_reset_issued", "admin_user", user.id,
                {"purpose": PURPOSE_RESET}, client_ip=client_ip, user_agent=user_agent,
            )
            return dto, raw_token

    def validate_token(self, raw_token: str,
                       allowed_purposes: tuple[str, ...] = PURPOSES) -> bool:
        if not isinstance(raw_token, str) or not raw_token:
            return False
        with self.session.begin():
            row = self.tokens.get_by_hash(self._hash(raw_token))
            if (row is None or row.expires_at <= self._now()
                    or row.purpose not in allowed_purposes):
                return False
            user = self.users.get_by_id(row.admin_user_id)
            return user is not None and user.is_active and user.deleted_at is None

    def set_password(self, raw_token: str, new_password: str, *,
                     client_ip: str | None = None,
                     user_agent: str | None = None) -> AdminUserOut:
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
            if row is None or row.expires_at <= now or row.purpose not in PURPOSES:
                raise DomainValidationError("This reset link is invalid or has expired.")
            if type(row.admin_user_id) is not int or not (1 <= row.admin_user_id <= MAX_ID):
                raise DomainValidationError("This reset link is invalid or has expired.")
            user = self.users.get_by_id(row.admin_user_id)
            if user is None or not user.is_active or user.deleted_at is not None:
                raise DomainValidationError("This reset link is invalid or has expired.")
            user.password_hash = new_hash
            user.password_initialized_at = now
            user.session_version = user.session_version + 1
            purpose = row.purpose
            self.tokens.delete_for_user(user.id)
            self.session.flush()
            dto = self._dto(user)
            AuditService(self.session).record(
                dto, "password_set", "admin_user", user.id,
                {"purpose": purpose}, client_ip=client_ip, user_agent=user_agent,
            )
            return dto

    def delete_token(self, raw_token: str, *, rollback_activation: bool = False) -> None:
        if not isinstance(raw_token, str) or not raw_token:
            return
        with immediate_begin(self.session):
            token_hash = self._hash(raw_token)
            if rollback_activation:
                row = self.tokens.get_by_hash(token_hash)
                if row is not None and row.purpose == PURPOSE_ACTIVATION:
                    user = self.users.get_by_id(row.admin_user_id)
                    if (user is not None and user.is_active
                            and user.password_initialized_at is None
                            and not user.is_super_admin):
                        user.is_active = False
                        self.session.flush()
            self.tokens.delete_by_hash(token_hash)
