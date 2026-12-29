from .order_line_out import OrderLineOut
from .out_model import OutModel


class OrderOut(OutModel):
    id: int
    table_id: int
    generation: int
    table_name: str
    status: str
    total_cents: int
    version: int
    created_at: int
    updated_at: int
    lines: list[OrderLineOut]
    can_edit: bool
    next_statuses: list[str]
