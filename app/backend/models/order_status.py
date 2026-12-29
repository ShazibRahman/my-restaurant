from enum import StrEnum


class OrderStatus(StrEnum):
    PLACED = "placed"
    PREPARING = "preparing"
    SERVED = "served"
    CANCELLED = "cancelled"
