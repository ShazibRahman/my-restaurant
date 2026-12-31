from sqlalchemy import ForeignKey, Integer
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class NotificationRead(Base):
    __tablename__ = "notification_reads"

    admin_user_id: Mapped[int] = mapped_column(
        ForeignKey("admin_users.id", ondelete="CASCADE"), primary_key=True
    )
    read_through: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
