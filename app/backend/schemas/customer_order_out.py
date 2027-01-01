from .order_line_out import OrderLineOut
from .out_model import OutModel


class CustomerOrderOut(OutModel):
    id: int
    status: str
    total_cents: int
    version: int
    created_at: int
    is_owner: bool
    can_edit_order: bool
    editable_seconds_remaining: int | None = None
    lines: list[OrderLineOut]
    staff_note: str | None = None
