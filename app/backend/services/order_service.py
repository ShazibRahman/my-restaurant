import hashlib
import json
import logging
import time
from collections.abc import Callable

from sqlalchemy.orm import Session

from ..database import immediate_begin
from ..exceptions import ConflictError, DomainValidationError, ForbiddenError, NotFoundError
from ..models import Order, OrderItem
from ..models.order_status import CANCELLED, PLACED
from ..repositories import MenuRepository, OrderRepository, TableRepository
from ..schemas._validators import clean_request_id, is_valid_id, require_id
from ..schemas import (
    CustomerOrderOut,
    CustomerOrdersPageOut,
    OrderLineOut,
    OrderOut,
    ReceiptOut,
    TableReceiptOut,
)
from .order_rules import (
    ALLOWED_TRANSITIONS,
    admin_can_edit,
    admin_next_statuses,
    customer_edit_block,
    customer_edit_seconds_remaining,
    line_total_cents,
    order_total_cents,
    validate_item_dict,
)

_COUNTER_MESSAGE = "please ask at the counter to change it."
_DELETE_LAST_LINE_MESSAGE = (
    "An order must keep at least one item. Please ask at the counter to cancel it instead."
)
_EMPTY_ORDER_MESSAGE = "An order must keep at least one item. Ask staff to cancel it instead."
_MAX_ITEMS = 50
_MAX_ITEM_UPDATES = 10_000
_MAX_STAFF_NOTE_LENGTH = 240
logger = logging.getLogger("restaurant.orders")


def _clean_staff_reason(reason: str | None) -> str | None:
    if reason is None:
        return None
    if not isinstance(reason, str):
        raise DomainValidationError("Please enter a reason for the order change.")
    clean = reason.strip()
    if not clean:
        raise DomainValidationError("Please enter a reason for the order change.")
    if len(clean) > _MAX_STAFF_NOTE_LENGTH:
        raise DomainValidationError("Reason must be at most 240 characters.")
    return clean


def _line_out(line: OrderItem) -> OrderLineOut:
    return OrderLineOut(
        item_id=line.item_id, name=line.name, unit_price_cents=line.unit_price_cents,
        qty=line.qty, line_total_cents=line_total_cents(line),
    )


def admin_order_out(order: Order) -> OrderOut:
    return OrderOut(
        id=order.id, table_id=order.table_id, generation=order.generation, table_name=order.table.name,
        status=order.status, total_cents=order.total_cents, version=order.version,
        created_at=order.created_at, updated_at=order.updated_at, lines=[_line_out(ln) for ln in order.lines],
        can_edit=admin_can_edit(order.status), next_statuses=list(admin_next_statuses(order.status)),
    )


def _receipt_out(order: Order, table_name: str) -> ReceiptOut:
    return ReceiptOut(
        order_id=order.id, table_name=table_name, status=order.status, created_at=order.created_at,
        lines=[_line_out(ln) for ln in order.lines], total_cents=order.total_cents,
    )


def _request_fingerprint(items: dict[int, int]) -> str:
    payload = json.dumps(sorted(items.items()), separators=(",", ":")).encode("ascii")
    return hashlib.sha256(payload).hexdigest()


class OrderService:
    def __init__(self, session: Session, *, clock: Callable[[], float] | None = None):
        self.session = session
        self.orders = OrderRepository(session)
        self.tables = TableRepository(session)
        self.menus = MenuRepository(session)
        self._clock = clock or time.time

    def _now(self) -> int:
        return int(self._clock())

    def place_order(self, table_id: int, generation: int, session_id: str, items: dict[int, int],
                    *, request_id: str | None = None) -> int:
        require_id(table_id, NotFoundError)
        if not isinstance(session_id, str) or not session_id:
            raise DomainValidationError("Please scan the QR code on your table to continue.")
        validate_item_dict(items, min_qty=1, allow_empty=False, max_len=_MAX_ITEMS)
        try:
            request_id = clean_request_id(request_id)
        except ValueError as exc:
            raise DomainValidationError(str(exc)) from None
        if not is_valid_id(generation):
            raise ForbiddenError("This table's sitting has ended — please scan the QR code on the table.")
        fingerprint = _request_fingerprint(items)
        with immediate_begin(self.session):
            table = self.tables.get_table(table_id)
            if table is None:
                raise NotFoundError("Table not found.")
            if table.generation != generation:
                raise ForbiddenError("This table's sitting has ended — please scan the QR code on the table.")
            if request_id is not None:
                existing = self.orders.get_by_request_id(request_id)
                if existing is not None:
                    if (existing.table_id == table_id and existing.generation == generation
                            and existing.session_id == session_id):
                        if existing.request_fingerprint is not None:
                            if existing.request_fingerprint == fingerprint:
                                logger.info(
                                    "order_place_duplicate order_id=%s table_id=%s "
                                    "generation=%s cust_sid=%s request_id_present=%s",
                                    existing.id, table_id, generation, session_id[:8], True,
                                )
                                return existing.id
                        else:
                            existing_items = {
                                line.item_id: line.qty for line in existing.lines
                                if line.item_id is not None
                            }
                            if existing_items == items:
                                logger.info(
                                    "order_place_duplicate order_id=%s table_id=%s "
                                    "generation=%s cust_sid=%s request_id_present=%s",
                                    existing.id, table_id, generation, session_id[:8], True,
                                )
                                return existing.id
                    raise ConflictError(
                        "This order was already submitted. Please reload the menu and try again."
                    )
            if table.orderer_session_id is not None and table.orderer_session_id != session_id:
                raise ForbiddenError(
                    "You can only view the menu and orders at this table — another phone is already ordering. "
                    "Please ask your friend who placed the order to add items for you, or ask at the counter to let your phone take over ordering."
                )
            table.orderer_session_id = session_id
            menu_map = self.menus.list_items_by_ids(list(items.keys()))
            if len(menu_map) != len(items) or any(
                not menu_map[k].is_available or not menu_map[k].category.is_active for k in items
            ):
                raise DomainValidationError("Some items are no longer available. Please review your cart.")
            now = self._now()
            lines = [
                OrderItem(item_id=k, name=menu_map[k].name, unit_price_cents=menu_map[k].price_cents, qty=q)
                for k, q in items.items()
            ]
            order = Order(
                table_id=table_id, generation=table.generation, session_id=session_id,
                request_id=request_id,
                request_fingerprint=fingerprint if request_id is not None else None,
                status=PLACED,
                total_cents=order_total_cents(lines),
                created_at=now, updated_at=now, lines=lines,
            )
            self.orders.add_order(order)
            return order.id

    def get_customer_orders(self, table_id: int, generation: int, session_id: str) -> CustomerOrdersPageOut:
        if not is_valid_id(table_id) or not is_valid_id(generation) or not isinstance(session_id, str):
            return CustomerOrdersPageOut(orders=[], bill_total_cents=0)
        with self.session.begin():
            orders = self.orders.list_for_table_generation(table_id, generation, limit=100)
            notes = self.orders.staff_notes_for_orders([order.id for order in orders])
            now = self._now()
            out_orders = []
            for order in orders:
                is_owner = order.session_id == session_id
                out_orders.append(CustomerOrderOut(
                    id=order.id, status=order.status, total_cents=order.total_cents,
                    version=order.version, created_at=order.created_at,
                    is_owner=is_owner,
                    can_edit_order=(
                        is_owner and customer_edit_block(order.status, order.created_at, now) is None
                    ),
                    editable_seconds_remaining=(
                        customer_edit_seconds_remaining(order.status, order.created_at, now)
                        if is_owner else None
                    ),
                    lines=[_line_out(ln) for ln in order.lines],
                    staff_note=notes.get(order.id),
                ))
            return CustomerOrdersPageOut(
                orders=out_orders,
                bill_total_cents=self.orders.sum_bill(table_id, generation),
            )

    @staticmethod
    def _require_version(order: Order, expected_version: int | None) -> None:
        if expected_version is not None and order.version != expected_version:
            raise ConflictError("This order changed in another window — reload the page and try again.")

    def _customer_editable_order(self, order_id: int, table_id: int, generation: int, session_id: str,
                                 expected_version: int | None = None) -> Order:
        if not is_valid_id(table_id) or not is_valid_id(generation) or not isinstance(session_id, str):
            raise NotFoundError("Order not found.")
        order = self.orders.get_order(order_id)
        if order is None or order.table_id != table_id or order.generation != generation:
            raise NotFoundError("Order not found.")
        if order.session_id != session_id:
            raise ForbiddenError(
                "Only the phone that placed this order can change it. "
                "Please ask your friend who ordered to change it, or ask at the counter to let your phone take over ordering."
            )
        self._require_version(order, expected_version)
        block = customer_edit_block(order.status, order.created_at, self._now())
        if block == "preparing":
            raise ConflictError("This order is being prepared — " + _COUNTER_MESSAGE)
        if block == "closed":
            raise ConflictError("This order can no longer be changed — " + _COUNTER_MESSAGE)
        if block == "window":
            raise ConflictError(
                "Orders can only be changed for one minute after they're placed — " + _COUNTER_MESSAGE
            )
        return order

    def _admin_editable_order(self, order_id: int, expected_version: int | None = None) -> Order:
        order = self.orders.get_order(order_id)
        if order is None:
            raise NotFoundError("Order not found.")
        if not admin_can_edit(order.status):
            raise ConflictError("Served or cancelled orders can no longer be edited.")
        self._require_version(order, expected_version)
        return order

    @staticmethod
    def _recalculate(order: Order, now: int) -> None:
        order.total_cents = order_total_cents(order.lines)
        order.version += 1
        order.updated_at = now

    def _edit_lines(self, order: Order, changes: dict[int, int], *, allow_new: bool, min_qty: int) -> None:
        """Apply a partial quantity update; qty 0 removes an existing line when min_qty is 0."""
        validate_item_dict(changes, min_qty=min_qty, allow_empty=True, max_len=_MAX_ITEM_UPDATES)
        existing_ids = {ln.item_id for ln in order.lines if ln.item_id is not None}
        effective = {k: v for k, v in changes.items() if v > 0 or k in existing_ids}
        if sum(1 for v in effective.values() if v > 0) > _MAX_ITEMS:
            raise DomainValidationError("You can update at most 50 different items at once.")

        new_ids = [k for k, v in effective.items() if v > 0 and k not in existing_ids]
        if new_ids and not allow_new:
            raise DomainValidationError(
                "You can only change items already on this order. To add something new, ask at the counter."
            )
        menu_map = self.menus.list_items_by_ids(new_ids) if new_ids else {}
        if any(k not in menu_map for k in new_ids):
            raise DomainValidationError("An item is no longer on the menu.")

        existing_by_id = {ln.item_id: ln for ln in order.lines if ln.item_id is not None}
        for k, v in effective.items():
            if k in existing_by_id:
                if v == 0:
                    order.lines.remove(existing_by_id[k])
                else:
                    existing_by_id[k].qty = v
            else:
                m = menu_map[k]
                order.lines.append(OrderItem(item_id=k, name=m.name, unit_price_cents=m.price_cents, qty=v))

        if len(order.lines) < 1:
            raise DomainValidationError("An order must keep at least one item. Please ask at the counter to cancel it instead.")
        if len(order.lines) > _MAX_ITEMS:
            raise DomainValidationError("This order already has 50 different items — please place a new order.")
        self._recalculate(order, self._now())

    def _delete_line(self, order: Order, item_id: int) -> None:
        line = next((ln for ln in order.lines if ln.item_id == item_id), None)
        if line is None:
            raise NotFoundError("That item is not on this order.")
        if len(order.lines) <= 1:
            raise DomainValidationError(_DELETE_LAST_LINE_MESSAGE)
        order.lines.remove(line)
        self._recalculate(order, self._now())

    def customer_update_items(self, order_id: int, table_id: int, generation: int,
                              session_id: str, items: dict[int, int],
                              *, expected_version: int | None = None) -> None:
        require_id(order_id, NotFoundError)
        if isinstance(items, dict) and any(type(v) is int and v == 0 for v in items.values()):
            raise DomainValidationError("Use the Delete button to remove an item from your order.")
        with immediate_begin(self.session):
            order = self._customer_editable_order(
                order_id, table_id, generation, session_id, expected_version
            )
            self._edit_lines(order, items, allow_new=False, min_qty=1)
            self.session.flush()

    def customer_delete_order_item(self, order_id: int, table_id: int, generation: int,
                                   session_id: str, item_id: int,
                                   *, expected_version: int | None = None) -> None:
        require_id(order_id, NotFoundError)
        require_id(item_id, NotFoundError)
        with immediate_begin(self.session):
            order = self._customer_editable_order(
                order_id, table_id, generation, session_id, expected_version
            )
            self._delete_line(order, item_id)
            self.session.flush()

    def admin_update_items(self, order_id: int, items: dict[int, int],
                           *, expected_version: int | None = None,
                           reason: str | None = None) -> None:
        require_id(order_id, NotFoundError)
        clean_reason = _clean_staff_reason(reason)
        with immediate_begin(self.session):
            order = self._admin_editable_order(order_id, expected_version)
            self._edit_lines(order, items, allow_new=True, min_qty=0)
            if clean_reason is not None:
                self.orders.set_staff_note(order.id, clean_reason, self._now())
            self.session.flush()

    def admin_delete_order_item(self, order_id: int, item_id: int,
                                *, expected_version: int | None = None,
                                reason: str | None = None) -> None:
        require_id(order_id, NotFoundError)
        require_id(item_id, NotFoundError)
        clean_reason = _clean_staff_reason(reason)
        with immediate_begin(self.session):
            order = self._admin_editable_order(order_id, expected_version)
            self._delete_line(order, item_id)
            if clean_reason is not None:
                self.orders.set_staff_note(order.id, clean_reason, self._now())
            self.session.flush()

    def get_receipt(self, order_id: int, *, table_id: int | None = None,
                    generation: int | None = None) -> ReceiptOut:
        require_id(order_id, NotFoundError)
        if (table_id is None) != (generation is None):
            raise NotFoundError("Order not found.")
        with self.session.begin():
            order = self.orders.get_order(order_id)
            if order is None:
                raise NotFoundError("Order not found.")
            if table_id is not None:
                table = self.tables.get_table(table_id) if is_valid_id(table_id) else None
                if (
                    table is None or not is_valid_id(generation)
                    or table.generation != generation
                    or order.table_id != table_id or order.generation != generation
                ):
                    raise NotFoundError("Order not found.")
            if order.status == CANCELLED:
                raise NotFoundError("No receipt is available for a cancelled order.")
            return _receipt_out(order, order.table.name)

    def get_table_receipt(self, table_id: int, generation: int | None = None) -> TableReceiptOut:
        require_id(table_id, NotFoundError)
        with self.session.begin():
            table = self.tables.get_table(table_id)
            if table is None:
                raise NotFoundError("Table not found.")
            if generation is None:
                generation = table.generation
            if not is_valid_id(generation) or table.generation != generation:
                raise NotFoundError("Table sitting not found.")
            orders = [
                o for o in self.orders.list_for_table_generation(table_id, generation, limit=None)
                if o.status != CANCELLED
            ]
            if not orders:
                raise NotFoundError("No orders for this table yet.")
            orders.sort(key=lambda o: o.id)
            return TableReceiptOut(
                table_name=table.name, generation=generation, generated_at=self._now(),
                orders=[_receipt_out(o, table.name) for o in orders],
                total_cents=sum(o.total_cents for o in orders),
            )

    def set_status(self, order_id: int, new_status: str, *, expected_version: int | None = None) -> None:
        require_id(order_id, NotFoundError)
        if not isinstance(new_status, str) or new_status not in ALLOWED_TRANSITIONS:
            raise DomainValidationError("Unknown order status.")
        with immediate_begin(self.session):
            order = self.orders.get_order(order_id)
            if order is None:
                raise NotFoundError("Order not found.")
            if new_status not in ALLOWED_TRANSITIONS[order.status]:
                raise ConflictError(f"Cannot change order status from '{order.status}' to '{new_status}'.")
            self._require_version(order, expected_version)
            order.status = new_status
            order.version += 1
            order.updated_at = self._now()
            self.session.flush()

    def get_admin_order(self, order_id: int) -> OrderOut:
        require_id(order_id, NotFoundError)
        with self.session.begin():
            order = self.orders.get_order(order_id)
            if order is None:
                raise NotFoundError("Order not found.")
            return admin_order_out(order)
