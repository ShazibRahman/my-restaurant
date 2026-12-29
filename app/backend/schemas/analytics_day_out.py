from .out_model import OutModel


class AnalyticsDayOut(OutModel):
    day: int
    date_iso: str
    earnings_cents: int
    orders_count: int
    is_selected: bool
    is_today: bool
