from sqlalchemy.orm import Session

from ..models import AuditLog


class AuditLogRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, entry: AuditLog) -> None:
        self.session.add(entry)
        self.session.flush()
