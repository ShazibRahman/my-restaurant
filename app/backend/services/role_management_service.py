"""Super Admin-only role and permission management."""

import time

from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..exceptions import DomainValidationError, NotFoundError
from ..models import Role
from ..repositories import AdminUserRepository, RolePermissionRepository, RoleRepository
from ..schemas import AdminUserOut, RoleIn, RoleOut
from ..security.permissions import is_valid_permission, with_view_permissions
from .audit_service import AuditService
from .authorization_service import AuthorizationService


class RoleManagementService:
    def __init__(self, session: Session):
        self.session = session
        self.roles = RoleRepository(session)
        self.role_permissions = RolePermissionRepository(session)
        self.users = AdminUserRepository(session)
        self.authz = AuthorizationService(session)

    def _out(self, role: Role) -> RoleOut:
        return RoleOut(
            id=role.id, name=role.name, description=role.description,
            permissions=self.role_permissions.list_for_role(role.id),
            assigned_users=self.users.count_active_role_assignments(role.id),
        )

    def _validate_permissions(self, permissions: list[str]) -> list[str]:
        if not permissions:
            raise DomainValidationError("Select at least one permission.")
        if any(not is_valid_permission(p) for p in permissions):
            raise DomainValidationError("Unknown permission.")
        return with_view_permissions(permissions)

    def list_roles(self, actor: AdminUserOut) -> list[RoleOut]:
        with self.session.begin():
            self.authz.ensure_super_admin(actor)
            return [self._out(role) for role in self.roles.list_all()]

    def create_role(self, actor: AdminUserOut, data: RoleIn, *,
                    client_ip: str | None = None,
                    user_agent: str | None = None) -> RoleOut:
        permissions = self._validate_permissions(data.permissions)
        with immediate_begin(self.session):
            self.authz.ensure_super_admin(actor)
            if self.roles.get_by_name(data.name) is not None:
                raise DomainValidationError("A role with this name already exists.")
            now = int(time.time())
            role = Role(
                name=data.name, description=data.description,
                created_at=now, updated_at=now,
            )
            self.roles.add(role)
            self.role_permissions.replace_for_role(role.id, permissions)
            AuditService(self.session).record(
                actor, "role_created", "role", role.id,
                {"name": role.name, "permissions": permissions},
                client_ip=client_ip, user_agent=user_agent,
            )
            return self._out(role)

    def update_role(self, actor: AdminUserOut, role_id: int, data: RoleIn, *,
                    client_ip: str | None = None,
                    user_agent: str | None = None) -> RoleOut:
        permissions = self._validate_permissions(data.permissions)
        with immediate_begin(self.session):
            self.authz.ensure_super_admin(actor)
            role = self.roles.get_by_id(role_id)
            if role is None:
                raise NotFoundError("Role not found.")
            existing = self.roles.get_by_name(data.name)
            if existing is not None and existing.id != role.id:
                raise DomainValidationError("A role with this name already exists.")
            old_name = role.name
            before = self.role_permissions.list_for_role(role.id)
            role.name = data.name
            role.description = data.description
            role.updated_at = int(time.time())
            self.role_permissions.replace_for_role(role.id, permissions)
            AuditService(self.session).record(
                actor, "role_updated", "role", role.id,
                {
                    "before": {"name": old_name, "permissions": before},
                    "after": {"name": role.name, "permissions": permissions},
                    "added": sorted(set(permissions) - set(before)),
                    "removed": sorted(set(before) - set(permissions)),
                },
                client_ip=client_ip, user_agent=user_agent,
            )
            self.session.flush()
            return self._out(role)

    def delete_role(self, actor: AdminUserOut, role_id: int, *,
                    client_ip: str | None = None,
                    user_agent: str | None = None) -> None:
        with immediate_begin(self.session):
            self.authz.ensure_super_admin(actor)
            role = self.roles.get_by_id(role_id)
            if role is None:
                raise NotFoundError("Role not found.")
            if self.users.count_active_role_assignments(role.id) > 0:
                raise DomainValidationError("This role is assigned to users.")
            permissions = self.role_permissions.list_for_role(role.id)
            AuditService(self.session).record(
                actor, "role_deleted", "role", role.id,
                {"name": role.name, "permissions": permissions},
                client_ip=client_ip, user_agent=user_agent,
            )
            self.roles.delete(role)
            self.session.flush()
