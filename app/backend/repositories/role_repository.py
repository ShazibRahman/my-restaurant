from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Role


class RoleRepository:
    def __init__(self, session: Session):
        self.session = session

    def get_by_id(self, role_id: int) -> Role | None:
        return self.session.get(Role, role_id)

    def get_by_name(self, name: str) -> Role | None:
        stmt = select(Role).where(func.lower(Role.name) == name.strip().lower())
        return self.session.scalars(stmt).first()

    def list_all(self) -> list[Role]:
        return list(self.session.scalars(select(Role).order_by(Role.name)))

    def add(self, role: Role) -> None:
        self.session.add(role)
        self.session.flush()

    def delete(self, role: Role) -> None:
        self.session.delete(role)
