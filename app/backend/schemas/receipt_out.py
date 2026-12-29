from .order_line_out import OrderLineOut
from .out_model import OutModel


class ReceiptOut(OutModel):
    order_id: int
    table_name: str
    status: str
    created_at: int
    lines: list[OrderLineOut]
    total_cents: int
