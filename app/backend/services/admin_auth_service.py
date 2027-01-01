import logging
import time

from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..exceptions import DomainValidationError, ForbiddenError, NotFoundError
from ..models import AdminUser, MAX_ID
from ..repositories import (
    AdminPasswordResetRepository,
    AdminUserRepository,
    SettingsRepository,
)
from ..schemas import AdminUserOut
from ..schemas._validators import clean_admin_identity, is_email
from ..security import PasswordHasher
from .audit_service import AuditService

logger = logging.getLogger("restaurant.auth")


class AdminAuthService:
    _hasher = PasswordHasher()
    _dummy_hash = _hasher.hash("timing-equalization-only-not-a-credential")

    def __init__(self, session: Session):
        self.session = session
        self.users = AdminUserRepository(session)

    @staticmethod
    def _clean_username(username) -> str:
        try:
            return clean_admin_identity(username)
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from None

    @staticmethod
    def _dto(user: AdminUser) -> AdminUserOut:
        return AdminUserOut(
            id=user.id, name=user.name, username=user.username,
            is_super_admin=user.is_super_admin, role_id=user.role_id,
            session_version=user.session_version, last_login_at=user.last_login_at,
        )

    @classmethod
    def _policy(cls, plain: str) -> None:
        try:
            cls._hasher.validate_policy(plain)
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from None

    def has_admins(self) -> bool:
        with self.session.begin():
            return self.users.count() > 0

    def bootstrap_admin(self, username, password, *, reset: bool = False) -> AdminUserOut | None:
        if not isinstance(password, str) or not password:
            return None
        self._policy(password)
        hashed = self._hasher.hash(password)
        if reset:
            clean = self._clean_username(username) if username is not None else None
            with immediate_begin(self.session):
                settings = SettingsRepository(self.session)
                consumed = settings.get("admin_reset_password_consumed")
                if consumed is not None and self._hasher.verify(consumed.value, password):
                    logger.info("admin_reset_skipped reason=already_consumed")
                    return None
                existing_super = self.users.get_super_admin(include_deleted=True)
                user = existing_super or self.users.get_first()
                now = int(time.time())
                if user is None:
                    user = AdminUser(
                        name=None, username=clean or "admin", password_hash=hashed,
                        is_active=True, is_super_admin=True, role_id=None,
                        password_initialized_at=now, deleted_at=None,
                        session_version=1, created_at=now, last_login_at=None,
                    )
                    self.users.add_user(user)
                else:
                    if clean is not None and clean != user.username:
                        collision = self.users.get_by_username(clean)
                        if collision is None or collision.id == user.id:
                            user.username = clean
                        else:
                            logger.warning(
                                "admin_reset_username_skipped user=%r env=%r reason=email_in_use",
                                user.username, clean,
                            )
                    if not user.is_super_admin and existing_super is None:
                        user.is_super_admin = True
                        user.role_id = None
                    user.password_hash = hashed
                    user.password_initialized_at = now
                    user.deleted_at = None
                    user.session_version = user.session_version + 1
                    user.is_active = True
                    AdminPasswordResetRepository(self.session).delete_for_user(user.id)
                settings.set("admin_reset_password_consumed", hashed)
                self.session.flush()
                return self._dto(user)
        with immediate_begin(self.session):
            if self.users.count() > 0:
                return None
            clean = self._clean_username(username if username is not None else "admin")
            now = int(time.time())
            user = AdminUser(
                name=None, username=clean, password_hash=hashed,
                is_active=True, is_super_admin=True, role_id=None,
                password_initialized_at=now, deleted_at=None,
                session_version=1, created_at=now, last_login_at=None,
            )
            self.users.add_user(user)
            self.session.flush()
            return self._dto(user)

    def sync_admin_email(self, username) -> AdminUserOut | None:
        if not isinstance(username, str):
            return None
        try:
            clean = clean_admin_identity(username)
        except ValueError:
            return None
        if not is_email(clean):
            return None
        with immediate_begin(self.session):
            user = self.users.get_super_admin()
            if user is None or user.username == clean:
                return None
            collision = self.users.get_by_username(clean)
            if collision is not None and collision.id != user.id:
                logger.warning(
                    "admin_email_sync_skipped user=%r env=%r reason=email_in_use",
                    user.username, clean,
                )
                return None
            user.username = clean
            self.session.flush()
            return self._dto(user)

    def _verified_credential(self, username, password) -> tuple[int, str] | None:
        if not isinstance(username, str) or not isinstance(password, str):
            return None
        clean = username.strip().lower()
        if not clean or len(clean) > 254 or not password or len(password) > PasswordHasher.MAX_LENGTH:
            return None
        with self.session.begin():
            row = self.users.get_by_username(clean)
            if (row is None or not row.is_active or row.deleted_at is not None
                    or row.password_initialized_at is None):
                hashed, user_id = self._dummy_hash, None
            else:
                hashed, user_id = row.password_hash, row.id
        valid = self._hasher.verify(hashed, password)
        return (user_id, hashed) if valid and user_id is not None else None

    def start_session(self, username, password) -> AdminUserOut | None:
        verified = self._verified_credential(username, password)
        if verified is None:
            return None
        user_id, expected_hash = verified
        with immediate_begin(self.session):
            user = self.users.get_by_id(user_id)
            if (user is None or not user.is_active or user.deleted_at is not None
                    or user.password_initialized_at is None
                    or user.password_hash != expected_hash):
                return None
            if self._hasher.needs_rehash(user.password_hash):
                user.password_hash = self._hasher.hash(password)
            user.last_login_at = int(time.time())
            user.session_version = user.session_version + 1
            self.session.flush()
            return self._dto(user)

    def get_active_session(self, user_id, session_version) -> AdminUserOut | None:
        if type(user_id) is not int or not (1 <= user_id <= MAX_ID):
            return None
        if type(session_version) is not int:
            return None
        with self.session.begin():
            user = self.users.get_by_id(user_id)
            if (user is None or not user.is_active or user.deleted_at is not None
                    or user.password_initialized_at is None
                    or user.session_version != session_version):
                return None
            return self._dto(user)

    def change_password(self, user_id: int, current_password: str, new_password: str,
                        *, client_ip: str | None = None,
                        user_agent: str | None = None) -> AdminUserOut:
        if type(user_id) is not int or not (1 <= user_id <= MAX_ID):
            raise NotFoundError("Admin user not found.")
        with self.session.begin():
            row = self.users.get_by_id(user_id)
            if row is None:
                raise NotFoundError("Admin user not found.")
            if not row.is_super_admin:
                raise ForbiddenError("Super Admin access is required.")
            hashed = row.password_hash
        if not self._hasher.verify(hashed, current_password):
            raise DomainValidationError("Current password is incorrect.")
        self._policy(new_password)
        new_hash = self._hasher.hash(new_password)
        with immediate_begin(self.session):
            user = self.users.get_by_id(user_id)
            if user is None:
                raise NotFoundError("Admin user not found.")
            if not user.is_super_admin:
                raise ForbiddenError("Super Admin access is required.")
            if user.password_hash != hashed:
                raise DomainValidationError("Current password is incorrect.")
            user.password_hash = new_hash
            user.session_version = user.session_version + 1
            AdminPasswordResetRepository(self.session).delete_for_user(user.id)
            self.session.flush()
            actor = self._dto(user)
            AuditService(self.session).record(
                actor, "password_changed", "admin_user", user.id, {},
                client_ip=client_ip, user_agent=user_agent,
            )
            return actor

    def bump_session_version(self, user_id: int) -> int:
        if type(user_id) is not int or not (1 <= user_id <= MAX_ID):
            raise NotFoundError("Admin user not found.")
        with immediate_begin(self.session):
            user = self.users.get_by_id(user_id)
            if user is None:
                raise NotFoundError("Admin user not found.")
            user.session_version = user.session_version + 1
            self.session.flush()
            return user.session_version
