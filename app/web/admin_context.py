from dataclasses import dataclass

from sqlalchemy.orm import Session

from ..backend.schemas import AdminUserOut, SettingsOut


@dataclass(frozen=True)
class AdminContext:
    session: Session
    admin: AdminUserOut
    settings: SettingsOut
