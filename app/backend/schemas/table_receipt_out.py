from .out_model import OutModel
from .receipt_out import ReceiptOut


class TableReceiptOut(OutModel):
    table_name: str
    generation: int
    generated_at: int
    orders: list[ReceiptOut]
    total_cents: int
