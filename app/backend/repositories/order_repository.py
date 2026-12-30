from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from ..models import Order, OrderStaffNote
from ..models.order_status import CANCELLED, FINISHED_STATUSES, OPEN_STATUSES


class OrderRepository:
    def __init__(self, session: Session):
        self.session = session

    def add_order(self, order: Order) -> None:
        self.session.add(order)
        self.session.flush()

    def get_order(self, order_id: int) -> Order | None:
        stmt = select(Order).where(Order.id == order_id).execution_options(populate_existing=True)
        return self.session.scalars(stmt).first()

    def get_by_request_id(self, request_id: str) -> Order | None:
        stmt = select(Order).where(Order.request_id == request_id).execution_options(populate_existing=True)
        return self.session.scalars(stmt).first()

    def list_for_table_generation(self, table_id: int, generation: int, limit: int | None = 100) -> list[Order]:
        stmt = (
            select(Order)
            .where(Order.table_id == table_id, Order.generation == generation)
            .order_by(Order.id.desc())
            .execution_options(populate_existing=True)
        )
        if limit is not None:
            stmt = stmt.limit(limit)
        return list(self.session.scalars(stmt).all())

    def list_for_table_generations(self, pairs: list[tuple[int, int]]) -> list[Order]:
        if not pairs:
            return []
        conds = [and_(Order.table_id == tid, Order.generation == gen) for tid, gen in pairs]
        stmt = select(Order).where(or_(*conds)).execution_options(populate_existing=True)
        return list(self.session.scalars(stmt).all())

    def list_active(self) -> list[Order]:
        stmt = (
            select(Order)
            .where(Order.status.in_(OPEN_STATUSES))
            .order_by(Order.id.asc())
            .execution_options(populate_existing=True)
        )
        return list(self.session.scalars(stmt).all())

    def list_recent_finished(self, limit: int = 50) -> list[Order]:
        stmt = (
            select(Order)
            .where(Order.status.in_(FINISHED_STATUSES))
            .order_by(Order.id.desc())
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return list(self.session.scalars(stmt).all())

    def list_recent(self, limit: int = 50) -> list[Order]:
        stmt = (
            select(Order)
            .order_by(Order.id.desc())
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return list(self.session.scalars(stmt).all())

    def max_id(self) -> int:
        return int(self.session.scalar(select(func.max(Order.id))) or 0)

    def count_after(self, order_id: int) -> int:
        stmt = select(func.count(Order.id)).where(Order.id > order_id)
        return int(self.session.scalar(stmt) or 0)

    def sum_bill(self, table_id: int, generation: int) -> int:
        stmt = select(func.coalesce(func.sum(Order.total_cents), 0)).where(
            Order.table_id == table_id,
            Order.generation == generation,
            Order.status != CANCELLED,
        )
        return int(self.session.scalar(stmt) or 0)

    def list_open(self, table_id: int, generation: int) -> list[Order]:
        stmt = select(Order).where(
            Order.table_id == table_id,
            Order.generation == generation,
            Order.status.in_(OPEN_STATUSES),
        ).order_by(Order.id.asc())
        return list(self.session.scalars(stmt).all())

    def staff_notes_for_orders(self, order_ids: list[int]) -> dict[int, str]:
        if not order_ids:
            return {}
        stmt = select(OrderStaffNote.order_id, OrderStaffNote.reason).where(
            OrderStaffNote.order_id.in_(order_ids)
        )
        return {order_id: reason for order_id, reason in self.session.execute(stmt).all()}

    def set_staff_note(self, order_id: int, reason: str, now: int) -> None:
        note = self.session.get(OrderStaffNote, order_id)
        if note is None:
            self.session.add(OrderStaffNote(order_id=order_id, reason=reason, updated_at=now))
        else:
            note.reason = reason
            note.updated_at = now
