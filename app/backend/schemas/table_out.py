from .out_model import OutModel


class TableOut(OutModel):
    id: int
    name: str
    qr_token: str
    generation: int
    orderer_session_id: str | None
    active_total_cents: int = 0
    open_order_count: int = 0
    has_billable_orders: bool = False

    @property
    def orderer_locked(self) -> bool:
        return self.orderer_session_id is not None
