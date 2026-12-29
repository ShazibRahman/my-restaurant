from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import DiningTable


class TableRepository:
    def __init__(self, session: Session):
        self.session = session

    def add_table(self, table: DiningTable) -> None:
        self.session.add(table)
        self.session.flush()

    def get_table(self, table_id: int) -> DiningTable | None:
        return self.session.get(DiningTable, table_id)

    def get_by_token(self, token: str) -> DiningTable | None:
        stmt = select(DiningTable).where(DiningTable.qr_token == token)
        return self.session.scalars(stmt).first()

    def get_by_name(self, name: str) -> DiningTable | None:
        stmt = select(DiningTable).where(DiningTable.name == name)
        return self.session.scalars(stmt).first()

    def token_exists(self, token: str) -> bool:
        stmt = select(DiningTable.id).where(DiningTable.qr_token == token)
        return self.session.scalars(stmt).first() is not None

    def list_tables(self) -> list[DiningTable]:
        stmt = select(DiningTable).order_by(DiningTable.id)
        return list(self.session.scalars(stmt).all())
