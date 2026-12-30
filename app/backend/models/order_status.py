from enum import StrEnum


class OrderStatus(StrEnum):
    PLACED = "placed"
    PREPARING = "preparing"
    SERVED = "served"
    CANCELLED = "cancelled"


PLACED = OrderStatus.PLACED.value
PREPARING = OrderStatus.PREPARING.value
SERVED = OrderStatus.SERVED.value
CANCELLED = OrderStatus.CANCELLED.value

OPEN_STATUSES = frozenset({PLACED, PREPARING})
FINISHED_STATUSES = frozenset({SERVED, CANCELLED})
ADMIN_EDIT_STATUSES = OPEN_STATUSES
STATUS_BUTTON_ORDER = (PREPARING, SERVED, CANCELLED)
ALLOWED_TRANSITIONS = {
    PLACED: frozenset({PREPARING, SERVED, CANCELLED}),
    PREPARING: frozenset({SERVED, CANCELLED}),
    SERVED: frozenset(),
    CANCELLED: frozenset(),
}
