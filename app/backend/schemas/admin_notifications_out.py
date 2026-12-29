from .admin_notification_out import AdminNotificationOut
from .out_model import OutModel


class AdminNotificationsOut(OutModel):
    items: list[AdminNotificationOut]
    unread: int
