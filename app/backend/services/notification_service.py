from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..repositories import OrderRepository, SettingsRepository
from ..schemas import AdminNotificationOut, AdminNotificationsOut


READ_THROUGH_KEY = "notifications_read_through"
PAGE_SIZE = 50


def read_through(settings: SettingsRepository) -> int:
    row = settings.get(READ_THROUGH_KEY)
    if row is None:
        return 0
    try:
        return max(0, int(row.value))
    except (TypeError, ValueError):
        return 0


def notification_feed(orders: OrderRepository, settings: SettingsRepository) -> AdminNotificationsOut:
    read = read_through(settings)
    recent = orders.list_recent(PAGE_SIZE)
    return AdminNotificationsOut(
        unread=orders.count_after(read),
        items=[
            AdminNotificationOut(
                id=o.id, table_name=o.table.name, total_cents=o.total_cents, created_at=o.created_at,
            )
            for o in recent
        ],
    )


class NotificationService:
    READ_THROUGH_KEY = READ_THROUGH_KEY
    PAGE_SIZE = PAGE_SIZE

    def __init__(self, session: Session):
        self.session = session
        self.orders = OrderRepository(session)
        self.settings = SettingsRepository(session)

    def ensure_initialized(self) -> None:
        with immediate_begin(self.session):
            if self.settings.get(self.READ_THROUGH_KEY) is not None:
                return
            self.settings.set(self.READ_THROUGH_KEY, str(self.orders.max_id()))

    def get_feed(self) -> AdminNotificationsOut:
        with self.session.begin():
            return notification_feed(self.orders, self.settings)

    def mark_all_read(self) -> int:
        with immediate_begin(self.session):
            latest = max(read_through(self.settings), self.orders.max_id())
            self.settings.set(self.READ_THROUGH_KEY, str(latest))
            return latest
