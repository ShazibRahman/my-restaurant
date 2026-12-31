from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..repositories import NotificationReadRepository, OrderRepository, SettingsRepository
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


class NotificationService:
    READ_THROUGH_KEY = READ_THROUGH_KEY
    PAGE_SIZE = PAGE_SIZE

    def __init__(self, session: Session):
        self.session = session
        self.orders = OrderRepository(session)
        self.settings = SettingsRepository(session)
        self.reads = NotificationReadRepository(session)

    def ensure_initialized(self) -> None:
        with immediate_begin(self.session):
            if self.settings.get(READ_THROUGH_KEY) is None:
                self.settings.set(READ_THROUGH_KEY, str(self.orders.max_id()))
            baseline = read_through(self.settings)
            self.reads.seed_missing(baseline)

    def feed(self, user_id: int) -> AdminNotificationsOut:
        marker = self.reads.get_read_through(user_id)
        if marker is None:
            marker = read_through(self.settings)
        recent = self.orders.list_recent(PAGE_SIZE)
        return AdminNotificationsOut(
            unread=self.orders.count_after(marker),
            items=[
                AdminNotificationOut(
                    id=o.id, table_name=o.table.name, total_cents=o.total_cents, created_at=o.created_at,
                )
                for o in recent
            ],
        )

    def mark_all_read(self, user_id: int) -> int:
        with immediate_begin(self.session):
            effective = self.reads.get_read_through(user_id)
            if effective is None:
                effective = read_through(self.settings)
            latest = max(effective, self.orders.max_id())
            self.reads.set_read_through(user_id, latest)
            return latest
