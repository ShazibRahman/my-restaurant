from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import Order


class AnalyticsRepository:
    def __init__(self, session: Session):
        self.session = session

    def list_served_between(self, start_ts: int, end_ts: int) -> list[Order]:
        stmt = (
            select(Order)
            .where(
                Order.status == "served",
                Order.updated_at >= start_ts,
                Order.updated_at < end_ts,
            )
            .order_by(Order.id.asc())
            .execution_options(populate_existing=True)
        )
        return list(self.session.scalars(stmt).all())
