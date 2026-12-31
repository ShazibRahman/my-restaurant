from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import AdminUser, NotificationRead


class NotificationReadRepository:
    def __init__(self, session: Session):
        self.session = session

    def get_read_through(self, user_id: int) -> int | None:
        row = self.session.get(NotificationRead, user_id)
        return None if row is None else int(row.read_through)

    def set_read_through(self, user_id: int, order_id: int) -> int:
        row = self.session.get(NotificationRead, user_id)
        if row is None:
            row = NotificationRead(admin_user_id=user_id, read_through=order_id)
            self.session.add(row)
        else:
            row.read_through = order_id
        self.session.flush()
        return int(row.read_through)

    def seed_missing(self, read_through: int) -> int:
        existing = set(self.session.scalars(select(NotificationRead.admin_user_id)))
        user_ids = list(self.session.scalars(select(AdminUser.id)))
        missing = [uid for uid in user_ids if uid not in existing]
        for uid in missing:
            self.session.add(NotificationRead(admin_user_id=uid, read_through=read_through))
        if missing:
            self.session.flush()
        return len(missing)
