from .out_model import OutModel


class BestSellerOut(OutModel):
    name: str
    qty: int
    revenue_cents: int
    share_pct: float
