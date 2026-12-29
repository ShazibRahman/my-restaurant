"""Pure order validation, totals, and status rules (no I/O)."""

from ..exceptions import DomainValidationError
from ..schemas._validators import is_valid_id

ALLOWED_TRANSITIONS = {
    "placed": frozenset({"preparing", "served", "cancelled"}),
    "preparing": frozenset({"served", "cancelled"}),
    "served": frozenset(),
    "cancelled": frozenset(),
}

CUSTOMER_EDIT_WINDOW_SECONDS = 60
ADMIN_EDIT_STATUSES = frozenset({"placed", "preparing"})
_STATUS_BUTTON_ORDER = ("preparing", "served", "cancelled")


def line_total_cents(line) -> int:
    return line.unit_price_cents * line.qty


def order_total_cents(lines) -> int:
    return sum(line_total_cents(line) for line in lines)


def admin_can_edit(status: str) -> bool:
    return status in ADMIN_EDIT_STATUSES


def admin_next_statuses(status: str) -> tuple[str, ...]:
    return tuple(s for s in _STATUS_BUTTON_ORDER if s in ALLOWED_TRANSITIONS.get(status, ()))


def customer_edit_block(status: str, created_at: int, now: int) -> str | None:
    if status == "placed" and (now - created_at) <= CUSTOMER_EDIT_WINDOW_SECONDS:
        return None
    if status == "preparing":
        return "preparing"
    if status != "placed":
        return "closed"
    return "window"


def validate_item_dict(changes, *, min_qty: int, allow_empty: bool, max_len: int) -> None:
    if not isinstance(changes, dict) or (not allow_empty and not changes) or len(changes) > max_len:
        raise DomainValidationError("Invalid item selection.")
    for key, qty in changes.items():
        if not is_valid_id(key) or type(qty) is not int or not (min_qty <= qty <= 20):
            raise DomainValidationError("Item quantities must be whole numbers in the allowed range.")
