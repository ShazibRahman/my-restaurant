from collections.abc import Iterable

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import AdminUser, RolePermission


class RolePermissionRepository:
    def __init__(self, session: Session):
        self.session = session

    def list_for_role(self, role_id: int) -> list[str]:
        stmt = (
            select(RolePermission.permission)
            .where(RolePermission.role_id == role_id)
            .order_by(RolePermission.permission)
        )
        return list(self.session.scalars(stmt))

    def replace_for_role(self, role_id: int, permissions: Iterable[str]) -> None:
        self.session.execute(
            delete(RolePermission).where(RolePermission.role_id == role_id)
        )
        self.session.flush()
        for permission in sorted(set(permissions)):
            self.session.add(RolePermission(role_id=role_id, permission=permission))
        self.session.flush()

    def permissions_for_user(self, user_id: int) -> frozenset[str]:
        stmt = (
            select(RolePermission.permission)
            .join(AdminUser, AdminUser.role_id == RolePermission.role_id)
            .where(AdminUser.id == user_id)
        )
        return frozenset(self.session.scalars(stmt))
