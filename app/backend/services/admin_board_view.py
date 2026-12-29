"""View data returned by the admin board read module."""

from dataclasses import dataclass

from ..schemas import AdminLiveOut, OrderOut, TableOut


@dataclass(frozen=True)
class AdminBoardView:
    active_orders: list[OrderOut]
    recent_finished: list[OrderOut]
    tables: list[TableOut]
    live: AdminLiveOut
