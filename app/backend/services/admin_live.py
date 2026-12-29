import hashlib
import json

from ..schemas import AdminLiveOrderOut, AdminLiveOut, AdminNotificationsOut, OrderOut, TableOut


def build_admin_live(
    active_orders: list[OrderOut], tables: list[TableOut], notifications: AdminNotificationsOut
) -> AdminLiveOut:
    state = {
        "orders": [
            (o.id, o.status, o.version, o.total_cents, o.table_id, o.generation)
            for o in active_orders
        ],
        "tables": [
            (t.id, t.name, t.generation, t.orderer_session_id, t.active_total_cents, t.open_order_count)
            for t in tables
        ],
    }
    digest = hashlib.sha256(json.dumps(state, separators=(",", ":")).encode()).hexdigest()
    return AdminLiveOut(
        revision=digest,
        orders=[
            AdminLiveOrderOut(id=o.id, table_name=o.table_name, total_cents=o.total_cents, status=o.status)
            for o in active_orders
        ],
        notifications=notifications.items,
        unread_count=notifications.unread,
    )
