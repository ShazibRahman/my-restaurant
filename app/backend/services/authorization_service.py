"""Live permission resolution and actor-scope rules (caller owns transactions)."""

from sqlalchemy.orm import Session

from ..exceptions import ForbiddenError, NotFoundError
from ..repositories import AdminUserRepository, RolePermissionRepository, RoleRepository
from ..schemas import AdminUserOut
from ..security.permissions import ALL_PERMISSIONS

_LANDING_PERMISSIONS = (
    ("/orders", "orders:view"),
    ("/analytics", "reports:view"),
    ("/menu", "menu:view"),
    ("/tables", "tables:view"),
    ("/settings", "settings:view"),
    ("/users", "users:view"),
)


class AuthorizationService:
    def __init__(self, session: Session):
        self.session = session
        self.users = AdminUserRepository(session)
        self.roles = RoleRepository(session)
        self.role_permissions = RolePermissionRepository(session)

    def permissions_for(self, user: AdminUserOut) -> frozenset[str]:
        if user.is_super_admin:
            return ALL_PERMISSIONS
        if user.role_id is None:
            return frozenset()
        return self.role_permissions.permissions_for_user(user.id)

    def can(self, user: AdminUserOut, permission: str) -> bool:
        return permission in self.permissions_for(user)

    def ensure_permission(self, user: AdminUserOut, permission: str) -> None:
        if not self.can(user, permission):
            raise ForbiddenError("You do not have permission to perform this action.")

    def ensure_super_admin(self, user: AdminUserOut) -> None:
        if not user.is_super_admin:
            raise ForbiddenError("Super Admin access is required.")

    def ensure_can_manage_user(self, actor: AdminUserOut, target: AdminUserOut) -> None:
        if target.is_super_admin:
            raise ForbiddenError("Super Admin accounts cannot be managed here.")
        if actor.id == target.id:
            raise ForbiddenError("You cannot manage your own account here.")
        if actor.is_super_admin:
            return
        if not self.permissions_for(target) <= self.permissions_for(actor):
            raise ForbiddenError("You cannot manage a user with permissions you do not have.")

    def ensure_can_assign_role(self, actor: AdminUserOut, role_id: int) -> None:
        role = self.roles.get_by_id(role_id)
        if role is None:
            raise NotFoundError("Role not found.")
        if actor.is_super_admin:
            return
        role_permissions = frozenset(self.role_permissions.list_for_role(role_id))
        if not role_permissions <= self.permissions_for(actor):
            raise ForbiddenError("You cannot assign a role with permissions you do not have.")

    def landing_path(self, user: AdminUserOut,
                     permissions: frozenset[str] | None = None) -> str | None:
        if user.is_super_admin:
            return "/orders"
        if permissions is None:
            permissions = self.permissions_for(user)
        for path, permission in _LANDING_PERMISSIONS:
            if permission in permissions:
                return path
        return None
