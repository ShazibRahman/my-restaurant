from .customer_order_out import CustomerOrderOut
from .out_model import OutModel


class CustomerOrdersPageOut(OutModel):
    orders: list[CustomerOrderOut]
    bill_total_cents: int
