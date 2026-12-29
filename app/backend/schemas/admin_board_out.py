from .order_out import OrderOut
from .out_model import OutModel


class AdminBoardOut(OutModel):
    active: list[OrderOut]
    recent_finished: list[OrderOut]
