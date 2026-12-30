from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..backend.schemas import AdminUserOut, SettingsOut


@dataclass(frozen=True)
class AdminContext:
    session: Session
    admin: AdminUserOut
    settings: SettingsOut
    permissions: frozenset[str] = frozenset()
    landing_path: str | None = None

    def can(self, permission: str) -> bool:
        return self.admin.is_super_admin or permission in self.permissions
