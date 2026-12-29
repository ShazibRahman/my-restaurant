import time

from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..exceptions import DomainValidationError, NotFoundError
from ..models import AdminUser, MAX_ID
from ..repositories import AdminPasswordResetRepository, AdminUserRepository
from ..schemas import AdminUserOut
from ..schemas._validators import clean_admin_identity, is_email
from ..security import PasswordHasher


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
            id=user.id, username=user.username, session_version=user.session_version,
            last_login_at=user.last_login_at,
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
        if reset:
            self._policy(password)
            clean = self._clean_username(username) if username is not None else None
            hashed = self._hasher.hash(password)
            with immediate_begin(self.session):
                user = self.users.get_first()
                now = int(time.time())
                if user is None:
                    user = AdminUser(
                        username=clean or "admin", password_hash=hashed, is_active=True, session_version=1,
                        created_at=now, last_login_at=None,
                    )
                    self.users.add_user(user)
                else:
                    if clean is not None:
                        user.username = clean
                    user.password_hash = hashed
                    user.session_version = user.session_version + 1
                    user.is_active = True
                    AdminPasswordResetRepository(self.session).delete_for_user(user.id)
                self.session.flush()
                return self._dto(user)
        self._policy(password)
        hashed = self._hasher.hash(password)
        with immediate_begin(self.session):
            if self.users.count() > 0:
                return None
            clean = self._clean_username(username if username is not None else "admin")
            user = AdminUser(
                username=clean, password_hash=hashed, is_active=True, session_version=1,
                created_at=int(time.time()), last_login_at=None,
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
            if self.users.count() != 1:
                return None
            user = self.users.get_first()
            if user is None or user.username == clean:
                return None
            user.username = clean
            self.session.flush()
            return self._dto(user)

    def _verified_user_id(self, username, password) -> int | None:
        if not isinstance(username, str) or not isinstance(password, str):
            return None
        clean = username.strip().lower()
        if not clean or not password:
            return None
        with self.session.begin():
            row = self.users.get_by_username(clean)
            if row is None or not row.is_active:
                hashed, user_id = self._dummy_hash, None
            else:
                hashed, user_id = row.password_hash, row.id
        valid = self._hasher.verify(hashed, password)
        return user_id if valid and user_id is not None else None

    def start_session(self, username, password) -> AdminUserOut | None:
        """Verify credentials outside the write lock, then rotate session_version so only this login stays valid."""
        user_id = self._verified_user_id(username, password)
        if user_id is None:
            return None
        with immediate_begin(self.session):
            user = self.users.get_by_id(user_id)
            if user is None or not user.is_active:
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
            if user is None or not user.is_active or user.session_version != session_version:
                return None
            return self._dto(user)

    def change_password(self, user_id: int, current_password: str, new_password: str) -> AdminUserOut:
        if type(user_id) is not int or not (1 <= user_id <= MAX_ID):
            raise NotFoundError("Admin user not found.")
        with self.session.begin():
            row = self.users.get_by_id(user_id)
            if row is None:
                raise NotFoundError("Admin user not found.")
            hashed = row.password_hash
        if not self._hasher.verify(hashed, current_password):
            raise DomainValidationError("Current password is incorrect.")
        self._policy(new_password)
        new_hash = self._hasher.hash(new_password)
        with immediate_begin(self.session):
            user = self.users.get_by_id(user_id)
            if user is None:
                raise NotFoundError("Admin user not found.")
            user.password_hash = new_hash
            user.session_version = user.session_version + 1
            AdminPasswordResetRepository(self.session).delete_for_user(user.id)
            self.session.flush()
            return self._dto(user)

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
