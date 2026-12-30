"""Deep read module for the admin orders page and live board snapshots."""

import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..repositories import OrderRepository, SettingsRepository, TableRepository
from ..schemas import AdminLiveOut
from .admin_board_view import AdminBoardView
from .admin_live import build_admin_live
from .notification_service import notification_feed
from .order_service import admin_order_out
from .table_service import current_table_out


class AdminBoardService:
    def __init__(self, session: Session, *, clock: Callable[[], float] | None = None):
        self.session = session
        self.orders = OrderRepository(session)
        self.tables = TableRepository(session)
        self.settings = SettingsRepository(session)
        self._clock = clock or time.time

    def page(self) -> AdminBoardView:
        return self._read(include_recent=True)

    def live(self) -> AdminLiveOut:
        return self._read(include_recent=False).live

    def _read(self, *, include_recent: bool) -> AdminBoardView:
        with immediate_begin(self.session):
            active_orders = [admin_order_out(o) for o in self.orders.list_active()]
            recent_finished = (
                [admin_order_out(o) for o in self.orders.list_recent_finished(50)]
                if include_recent else []
            )
            table_rows = self.tables.list_tables()
            current_orders = self.orders.list_for_table_generations(
                [(t.id, t.generation) for t in table_rows]
            )
            grouped: dict[int, list] = {}
            for order in current_orders:
                grouped.setdefault(order.table_id, []).append(order)
            now = int(self._clock())
            tables = [current_table_out(t, grouped.get(t.id, []), now) for t in table_rows]
            feed = notification_feed(self.orders, self.settings)
            live = build_admin_live(active_orders, tables, feed)
            return AdminBoardView(active_orders, recent_finished, tables, live)
