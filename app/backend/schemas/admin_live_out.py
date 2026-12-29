from .admin_live_order_out import AdminLiveOrderOut
from .admin_notification_out import AdminNotificationOut
from .out_model import OutModel


class AdminLiveOut(OutModel):
    revision: str
    orders: list[AdminLiveOrderOut]
    notifications: list[AdminNotificationOut]
    unread_count: int
