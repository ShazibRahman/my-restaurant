from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import AdminUser


class AdminUserRepository:
    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, user_id: int) -> AdminUser | None:
        return self.session.get(AdminUser, user_id)

    def get_by_username(self, username: str) -> AdminUser | None:
        stmt = select(AdminUser).where(AdminUser.username == username)
        return self.session.scalars(stmt).first()

    def get_first(self) -> AdminUser | None:
        return self.session.scalars(select(AdminUser).order_by(AdminUser.id)).first()

    def count(self) -> int:
        return int(self.session.scalar(select(func.count()).select_from(AdminUser)) or 0)

    def add_user(self, user: AdminUser) -> None:
        self.session.add(user)
        self.session.flush()
