import secrets
import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..exceptions import ConflictError, DomainValidationError, NotFoundError
from ..models import DiningTable
from ..models.order_status import CANCELLED, OPEN_STATUSES
from ..repositories import OrderRepository, TableRepository
from ..schemas import TableIn, TableOut
from ..schemas._validators import is_valid_id, require_id

AUTO_RELEASE_AFTER_SECONDS = 60 * 60


def table_out(table: DiningTable, totals: tuple[int, int] = (0, 0),
              *, has_billable_orders: bool = False) -> TableOut:
    return TableOut(
        id=table.id, name=table.name, qr_token=table.qr_token, generation=table.generation,
        orderer_session_id=table.orderer_session_id,
        active_total_cents=totals[0], open_order_count=totals[1],
        has_billable_orders=has_billable_orders,
    )


def should_release_if_idle(table: DiningTable, orders: list, now: int) -> bool:
    return bool(
        orders
        and not any(o.status in OPEN_STATUSES for o in orders)
        and now - max(o.updated_at for o in orders) >= AUTO_RELEASE_AFTER_SECONDS
    )


def release_if_idle(table: DiningTable, orders: list, now: int) -> bool:
    """Auto-open a fresh sitting once every order is terminal and the latest is >= 1 hour old."""
    if not should_release_if_idle(table, orders, now):
        return False
    table.orderer_session_id = None
    table.generation = table.generation + 1
    return True


def table_snapshot(table: DiningTable, orders: list) -> TableOut:
    """Pure display snapshot; never mutates the table."""
    total = sum(o.total_cents for o in orders if o.status != CANCELLED)
    open_count = sum(1 for o in orders if o.status in OPEN_STATUSES)
    has_billable = any(o.status != CANCELLED for o in orders)
    return table_out(table, (total, open_count), has_billable_orders=has_billable)


def current_table_out(table: DiningTable, orders: list, now: int) -> TableOut:
    """Resolve lazy auto-open, then return the display snapshot."""
    if release_if_idle(table, orders, now):
        return table_out(table)
    return table_snapshot(table, orders)


class TableService:
    def __init__(self, session: Session, *, clock: Callable[[], float] | None = None):
        self.session = session
        self.tables = TableRepository(session)
        self.orders = OrderRepository(session)
        self._clock = clock or time.time

    def _now(self) -> int:
        return int(self._clock())

    @staticmethod
    def _new_qr_token(tables: TableRepository) -> str:
        while True:
            token = secrets.token_urlsafe(16)
            if not tables.token_exists(token):
                return token

    def create_table(self, data: TableIn) -> int:
        if not isinstance(data, TableIn):
            raise DomainValidationError("Invalid table name.")
        with immediate_begin(self.session):
            if self.tables.get_by_name(data.name) is not None:
                raise DomainValidationError("Table name already exists.")
            table = DiningTable(name=data.name, qr_token=self._new_qr_token(self.tables), generation=1)
            self.tables.add_table(table)
            return table.id

    def _current_sitting_orders(self, table: DiningTable) -> list:
        return self.orders.list_for_table_generation(table.id, table.generation, limit=None)

    def list_tables(self) -> list[TableOut]:
        with self.session.begin():
            tables = self.tables.list_tables()
            current_orders = self.orders.list_for_table_generations([(t.id, t.generation) for t in tables])
            grouped: dict[int, list] = {}
            for order in current_orders:
                grouped.setdefault(order.table_id, []).append(order)
            now = self._now()
            if not any(should_release_if_idle(t, grouped.get(t.id, []), now) for t in tables):
                return [table_snapshot(t, grouped.get(t.id, [])) for t in tables]
        with immediate_begin(self.session):
            tables = self.tables.list_tables()
            current_orders = self.orders.list_for_table_generations([(t.id, t.generation) for t in tables])
            grouped = {}
            for order in current_orders:
                grouped.setdefault(order.table_id, []).append(order)
            now = self._now()
            return [current_table_out(table, grouped.get(table.id, []), now) for table in tables]

    def get_by_token(self, token: str) -> TableOut | None:
        if not isinstance(token, str) or not token:
            return None
        with self.session.begin():
            table = self.tables.get_by_token(token)
            if table is None:
                return None
            orders = self._current_sitting_orders(table)
            if not should_release_if_idle(table, orders, self._now()):
                return table_snapshot(table, orders)
        with immediate_begin(self.session):
            table = self.tables.get_by_token(token)
            if table is None:
                return None
            return current_table_out(table, self._current_sitting_orders(table), self._now())

    def get_current(self, table_id: int, generation: int) -> TableOut | None:
        if not is_valid_id(table_id) or not is_valid_id(generation):
            return None
        with self.session.begin():
            table = self.tables.get_table(table_id)
            if table is None:
                return None
            orders = self._current_sitting_orders(table)
            if not should_release_if_idle(table, orders, self._now()):
                return table_snapshot(table, orders) if table.generation == generation else None
        with immediate_begin(self.session):
            table = self.tables.get_table(table_id)
            if table is None:
                return None
            result = current_table_out(table, self._current_sitting_orders(table), self._now())
            if table.generation != generation:
                return None
            return result

    @staticmethod
    def _require_generation(table: DiningTable, expected_generation: int | None) -> None:
        if expected_generation is not None and table.generation != expected_generation:
            raise ConflictError(f"{table.name} changed in another window — reload the page and try again.")

    def reset_orderer(self, table_id: int, *, expected_generation: int | None = None) -> None:
        require_id(table_id, NotFoundError)
        with immediate_begin(self.session):
            table = self.tables.get_table(table_id)
            if table is None:
                raise NotFoundError("Table not found.")
            self._require_generation(table, expected_generation)
            table.orderer_session_id = None

    def close_table(self, table_id: int, *, expected_generation: int | None = None) -> None:
        require_id(table_id, NotFoundError)
        with immediate_begin(self.session):
            table = self.tables.get_table(table_id)
            if table is None:
                raise NotFoundError("Table not found.")
            self._require_generation(table, expected_generation)
            open_orders = self.orders.list_open(table_id, table.generation)
            if open_orders:
                not_served = ", ".join(f"#{o.id} ({o.status})" for o in open_orders)
                raise ConflictError(
                    f"Cannot close {table.name} yet — these orders have not been served: {not_served}. "
                    "Mark every order served (or cancel it) before closing the table."
                )
            table.orderer_session_id = None
            table.generation = table.generation + 1
            self.session.flush()

    def rotate_qr(self, table_id: int, *, expected_generation: int | None = None) -> str:
        require_id(table_id, NotFoundError)
        with immediate_begin(self.session):
            table = self.tables.get_table(table_id)
            if table is None:
                raise NotFoundError("Table not found.")
            self._require_generation(table, expected_generation)
            token = self._new_qr_token(self.tables)
            table.qr_token = token
            self.session.flush()
            return token
