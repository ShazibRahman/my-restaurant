from .out_model import OutModel


class AdminNotificationOut(OutModel):
    id: int
    table_name: str
    total_cents: int
    created_at: int
