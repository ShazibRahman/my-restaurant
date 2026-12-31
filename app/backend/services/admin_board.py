"""Deep read module for the admin orders page and live board snapshots."""

import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from ..repositories import OrderRepository
from ..schemas import AdminLiveOut
from .admin_board_view import AdminBoardView
from .admin_live import build_admin_live
from .notification_service import NotificationService
from .order_service import admin_order_out
from .table_service import TableService


class AdminBoardService:
    def __init__(self, session: Session, *, clock: Callable[[], float] | None = None):
        self.session = session
        self.orders = OrderRepository(session)
        self.notifications = NotificationService(session)
        self._clock = clock or time.time
        self.table_service = TableService(session, clock=self._clock)

    def page(self, user_id: int) -> AdminBoardView:
        return self._read(user_id, include_recent=True)

    def live(self, user_id: int) -> AdminLiveOut:
        return self._read(user_id, include_recent=False).live

    def _read(self, user_id: int, *, include_recent: bool) -> AdminBoardView:
        tables = self.table_service.list_tables()
        with self.session.begin():
            active_orders = [admin_order_out(o) for o in self.orders.list_active()]
            recent_finished = (
                [admin_order_out(o) for o in self.orders.list_recent_finished(50)]
                if include_recent else []
            )
            feed = self.notifications.feed(user_id)
            live = build_admin_live(active_orders, tables, feed)
            return AdminBoardView(active_orders, recent_finished, tables, live)
