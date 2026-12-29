from .out_model import OutModel


class AdminLiveOrderOut(OutModel):
    id: int
    table_name: str
    total_cents: int
    status: str
