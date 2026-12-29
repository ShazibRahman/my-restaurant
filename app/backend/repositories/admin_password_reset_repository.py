from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..models import AdminPasswordReset


class AdminPasswordResetRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, reset: AdminPasswordReset) -> None:
        self.session.add(reset)
        self.session.flush()

    def get_by_hash(self, token_hash: str) -> AdminPasswordReset | None:
        stmt = select(AdminPasswordReset).where(AdminPasswordReset.token_hash == token_hash)
        return self.session.scalars(stmt).first()

    def delete_for_user(self, admin_user_id: int) -> None:
        self.session.execute(
            delete(AdminPasswordReset).where(AdminPasswordReset.admin_user_id == admin_user_id)
        )

    def delete_expired_for_user(self, admin_user_id: int, now: int) -> None:
        self.session.execute(
            delete(AdminPasswordReset).where(
                AdminPasswordReset.admin_user_id == admin_user_id,
                AdminPasswordReset.expires_at <= now,
            )
        )

    def delete_by_hash(self, token_hash: str) -> int:
        result = self.session.execute(
            delete(AdminPasswordReset).where(AdminPasswordReset.token_hash == token_hash)
        )
        return int(result.rowcount or 0)
