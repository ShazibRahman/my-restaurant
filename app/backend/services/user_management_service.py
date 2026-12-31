"""Delegated staff account lifecycle with strict escalation guards."""

import time

from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..exceptions import DomainValidationError, NotFoundError
from ..models import AdminUser
from ..repositories import (
    AdminUserRepository,
    RolePermissionRepository,
    RoleRepository,
)
from ..schemas import AdminUserOut, RoleOut, StaffUserIn, StaffUserOut
from .account_token_service import AccountTokenService, purpose_for_password_state
from .audit_service import AuditService
from .authorization_service import AuthorizationService


class UserManagementService:
    def __init__(self, session: Session, token_service: AccountTokenService,
                 email_cooldown):
        self.session = session
        self.users = AdminUserRepository(session)
        self.roles = RoleRepository(session)
        self.role_permissions = RolePermissionRepository(session)
        self.token_service = token_service
        self.email_cooldown = email_cooldown
        self.authz = AuthorizationService(session)

    @staticmethod
    def email_cooldown_key(user_id: int) -> str:
        return f"account-email:{user_id}"

    def _start_email_cooldown(self, user_id: int) -> None:
        remaining = self.email_cooldown.try_start(self.email_cooldown_key(user_id))
        if remaining:
            if remaining >= 60:
                wait = f"{max(1, (remaining + 59) // 60)} minute(s)"
            else:
                wait = f"{remaining} second(s)"
            raise DomainValidationError(
                f"Please wait {wait} before sending another account email."
            )

    def _clear_email_cooldown(self, user_id: int) -> None:
        self.email_cooldown.clear(self.email_cooldown_key(user_id))

    @staticmethod
    def _auth_dto(user: AdminUser) -> AdminUserOut:
        return AdminUserOut(
            id=user.id, name=user.name, username=user.username,
            is_super_admin=user.is_super_admin, role_id=user.role_id,
            session_version=user.session_version, last_login_at=user.last_login_at,
        )

    def _out(self, user: AdminUser) -> StaffUserOut:
        role = self.roles.get_by_id(user.role_id) if user.role_id is not None else None
        if user.deleted_at is not None:
            status = "deleted"
        elif user.is_super_admin:
            status = "super_admin"
        elif not user.is_active:
            status = "disabled"
        elif user.password_initialized_at is None:
            status = "setup_pending"
        else:
            status = "active"
        return StaffUserOut(
            id=user.id, name=user.name, username=user.username,
            role_id=user.role_id, role_name=role.name if role else None,
            is_super_admin=user.is_super_admin, is_active=user.is_active,
            deleted_at=user.deleted_at,
            password_initialized_at=user.password_initialized_at,
            last_login_at=user.last_login_at, created_at=user.created_at,
            status=status,
        )

    def _require(self, actor: AdminUserOut, permission: str) -> None:
        self.authz.ensure_permission(actor, permission)

    def _target(self, user_id: int) -> AdminUser:
        user = self.users.get_by_id(user_id)
        if user is None or user.deleted_at is not None:
            raise NotFoundError("User not found.")
        return user

    def list_users(self, actor: AdminUserOut) -> list[StaffUserOut]:
        with self.session.begin():
            self._require(actor, "users:view")
            return [self._out(user) for user in self.users.list_staff()]

    def assignable_roles(self, actor: AdminUserOut) -> list[RoleOut]:
        with self.session.begin():
            self._require(actor, "users:view")
            actor_permissions = self.authz.permissions_for(actor)
            options = []
            for role in self.roles.list_all():
                permissions = self.role_permissions.list_for_role(role.id)
                if actor.is_super_admin or frozenset(permissions) <= actor_permissions:
                    options.append(RoleOut(
                        id=role.id, name=role.name, description=role.description,
                        permissions=permissions,
                        assigned_users=self.users.count_active_role_assignments(role.id),
                    ))
            return options

    def create_user(self, actor: AdminUserOut, data: StaffUserIn, *,
                    client_ip: str | None = None,
                    user_agent: str | None = None) -> StaffUserOut:
        with immediate_begin(self.session):
            self._require(actor, "users:create")
            self.authz.ensure_can_assign_role(actor, data.role_id)
            if self.users.get_by_username(data.username) is not None:
                raise DomainValidationError("A user with this email already exists.")
            now = int(time.time())
            user = AdminUser(
                name=data.name, username=data.username, password_hash="",
                is_active=False, is_super_admin=False, role_id=data.role_id,
                password_initialized_at=None, deleted_at=None,
                session_version=1, created_at=now, last_login_at=None,
            )
            self.users.add_user(user)
            AuditService(self.session).record(
                actor, "user_created", "admin_user", user.id,
                {"name": user.name, "username": user.username, "role_id": user.role_id},
                client_ip=client_ip, user_agent=user_agent,
            )
            return self._out(user)

    def update_user(self, actor: AdminUserOut, user_id: int, data: StaffUserIn, *,
                    client_ip: str | None = None,
                    user_agent: str | None = None) -> StaffUserOut:
        with immediate_begin(self.session):
            self._require(actor, "users:edit")
            target = self._target(user_id)
            self.authz.ensure_can_manage_user(actor, self._auth_dto(target))
            self.authz.ensure_can_assign_role(actor, data.role_id)
            collision = self.users.get_by_username(data.username)
            if collision is not None and collision.id != target.id:
                raise DomainValidationError("A user with this email already exists.")
            before = {"name": target.name, "username": target.username, "role_id": target.role_id}
            email_changed = target.username != data.username
            target.name = data.name
            target.username = data.username
            target.role_id = data.role_id
            if email_changed:
                self.token_service.delete_all(target.id)
            self.session.flush()
            AuditService(self.session).record(
                actor, "user_updated", "admin_user", target.id,
                {"before": before, "after": {
                    "name": target.name, "username": target.username, "role_id": target.role_id,
                }},
                client_ip=client_ip, user_agent=user_agent,
            )
            return self._out(target)

    def enable_user(self, actor: AdminUserOut, user_id: int, *, email_ready: bool,
                    client_ip: str | None = None,
                    user_agent: str | None = None) -> tuple[StaffUserOut, str | None]:
        started = False
        target_id = user_id
        try:
            with immediate_begin(self.session):
                self._require(actor, "users:enable")
                target = self._target(user_id)
                self.authz.ensure_can_manage_user(actor, self._auth_dto(target))
                if not target.is_super_admin and target.role_id is None:
                    raise DomainValidationError("Assign a role before enabling this user.")
                if target.is_active:
                    raise DomainValidationError("User is already enabled.")
                needs_setup = target.password_initialized_at is None
                if needs_setup and not email_ready:
                    raise DomainValidationError("Email is not configured; cannot send setup link.")
                if needs_setup:
                    self._start_email_cooldown(target.id)
                    started = True
                target.is_active = True
                self.session.flush()
                raw_token = self.token_service.issue(target, "activation") if needs_setup else None
                AuditService(self.session).record(
                    actor, "user_enabled", "admin_user", target.id,
                    {"setup_email": raw_token is not None},
                    client_ip=client_ip, user_agent=user_agent,
                )
                return self._out(target), raw_token
        except Exception:
            if started:
                self._clear_email_cooldown(target_id)
            raise

    def disable_user(self, actor: AdminUserOut, user_id: int, *,
                     client_ip: str | None = None,
                     user_agent: str | None = None) -> StaffUserOut:
        with immediate_begin(self.session):
            self._require(actor, "users:disable")
            target = self._target(user_id)
            self.authz.ensure_can_manage_user(actor, self._auth_dto(target))
            target.is_active = False
            target.session_version = target.session_version + 1
            self.token_service.delete_all(target.id)
            AuditService(self.session).record(
                actor, "user_disabled", "admin_user", target.id, {},
                client_ip=client_ip, user_agent=user_agent,
            )
            return self._out(target)

    def delete_user(self, actor: AdminUserOut, user_id: int, *,
                    client_ip: str | None = None,
                    user_agent: str | None = None) -> StaffUserOut:
        with immediate_begin(self.session):
            self._require(actor, "users:delete")
            target = self._target(user_id)
            self.authz.ensure_can_manage_user(actor, self._auth_dto(target))
            target.deleted_at = int(time.time())
            target.is_active = False
            target.session_version = target.session_version + 1
            self.token_service.delete_all(target.id)
            AuditService(self.session).record(
                actor, "user_deleted", "admin_user", target.id,
                {"username": target.username},
                client_ip=client_ip, user_agent=user_agent,
            )
            return self._out(target)

    def issue_reset(self, actor: AdminUserOut, user_id: int, *, email_ready: bool,
                    client_ip: str | None = None,
                    user_agent: str | None = None) -> tuple[StaffUserOut, str]:
        started = False
        try:
            with immediate_begin(self.session):
                self.authz.ensure_super_admin(actor)
                target = self._target(user_id)
                self.authz.ensure_can_manage_user(actor, self._auth_dto(target))
                if not target.is_active:
                    raise DomainValidationError("Enable the user before issuing a password link.")
                if not target.is_super_admin and target.role_id is None:
                    raise DomainValidationError("Assign a role before issuing a password link.")
                if not email_ready:
                    raise DomainValidationError("Email is not configured; cannot send password link.")
                self._start_email_cooldown(target.id)
                started = True
                purpose = purpose_for_password_state(target.password_initialized_at)
                raw_token = self.token_service.issue(target, purpose)
                AuditService(self.session).record(
                    actor, "user_password_reset_issued", "admin_user", target.id,
                    {"purpose": purpose},
                    client_ip=client_ip, user_agent=user_agent,
                )
                return self._out(target), raw_token
        except Exception:
            if started:
                self._clear_email_cooldown(user_id)
            raise
