from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base

if TYPE_CHECKING:
    from .order import Order


class OrderStaffNote(Base):
    __tablename__ = "order_staff_notes"

    order_id: Mapped[int] = mapped_column(
        ForeignKey("orders.id", ondelete="CASCADE"), primary_key=True
    )
    reason: Mapped[str] = mapped_column(String(240), nullable=False)
    updated_at: Mapped[int] = mapped_column(Integer, nullable=False)

    order: Mapped["Order"] = relationship()
