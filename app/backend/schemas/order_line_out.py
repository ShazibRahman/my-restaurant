from .out_model import OutModel


class OrderLineOut(OutModel):
    item_id: int | None
    name: str
    unit_price_cents: int
    qty: int
    line_total_cents: int
