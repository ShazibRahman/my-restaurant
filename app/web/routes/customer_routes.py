"""Customer-facing HTTP routes."""

import logging
import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from ...backend.models.order_status import CANCELLED
from ...backend.schemas import CartOrderIn, ItemsUpdateIn
from ..dependencies import (
    MenuSvc,
    OrderSvc,
    SettingsSvc,
    TableSvc,
    customer_session,
    form_dict,
    parse_version,
    rate_limit_response,
    redirect_to,
    require_customer,
)
from ..customer_session import CustomerSession
from ..form_action import execute_action
from ..pdf import order_receipt_pdf_response, table_receipt_pdf_response
from ..rendering import render

router = APIRouter()
logger = logging.getLogger("restaurant.orders")


def _order_modify_rate_limit(request: Request, sess, table):
    config = request.app.state.rate_limit_config
    retry_after = request.app.state.rate_limiter.check(
        (config.order_modify_session, f"cust:{sess.sid}"),
        (config.order_modify_table, f"table:{table.id}:{table.generation}"),
    )
    if not retry_after:
        return None
    return rate_limit_response(request, retry_after, policy="order_modify")


@router.get("/")
def landing(request: Request, tables: TableSvc, orders: OrderSvc):
    sess = customer_session(request)
    table = tables.get_current(sess.table_id, sess.generation) if sess is not None else None
    if table is not None and table.qr_token == sess.qr_token:
        return RedirectResponse("/menu", status_code=303)
    return render(request, "landing.html")


@router.get("/t/{token}")
def scan_table(request: Request, token: str, tables: TableSvc, orders: OrderSvc):
    table = tables.get_by_token(token)
    if table is None:
        client_ip = request.client.host if request.client else "unknown"
        retry_after = request.app.state.rate_limiter.check(
            (request.app.state.rate_limit_config.invalid_qr, f"ip:{client_ip}")
        )
        if retry_after:
            return rate_limit_response(request, retry_after, policy="invalid_qr")
        logger.warning("qr_scan_invalid client=%s", client_ip)
        return render(
            request, "error.html",
            {"message": "That QR code is not valid. Please ask staff for help."}, status_code=404,
        )
    logger.info("table_scanned table_id=%s generation=%s client=%s",
                table.id, table.generation,
                request.client.host if request.client else "unknown")
    existing = customer_session(request)
    sid = existing.sid if existing is not None else secrets.token_hex(16)
    response = RedirectResponse("/menu", status_code=303)
    CustomerSession.issue(request, response, sid, table.id, table.generation, table.qr_token)
    return response


@router.get("/menu")
def menu(request: Request, tables: TableSvc, menus: MenuSvc, orders: OrderSvc,
         settings: SettingsSvc):
    sess, table = require_customer(request, tables)
    retry_after = request.app.state.rate_limiter.check(
        (request.app.state.rate_limit_config.customer_menu, f"cust:{sess.sid}")
    )
    if retry_after:
        return rate_limit_response(request, retry_after, policy="customer_menu")
    page = orders.get_customer_orders(table.id, table.generation, sess.sid)
    return render(request, "menu.html", {
        "menu": menus.get_menu(include_hidden=False),
        "table": table,
        "is_orderer": table.orderer_session_id in (None, sess.sid),
        "table_has_orders": bool(page.orders),
    }, settings=settings.get_settings())


@router.post("/orders")
def place_order(request: Request, tables: TableSvc, orders: OrderSvc, cart: str = Form(...),
                request_id: str = Form("")):
    sess, table = require_customer(request, tables)
    config = request.app.state.rate_limit_config
    retry_after = request.app.state.rate_limiter.check(
        (config.order_place_session, f"cust:{sess.sid}"),
        (config.order_place_table, f"table:{table.id}:{table.generation}"),
    )
    if retry_after:
        return rate_limit_response(request, retry_after, policy="order_place")

    created = {}

    def parse():
        return CartOrderIn(items=cart, request_id=request_id)

    def action(data):
        created["order_id"] = orders.place_order(
            table.id, table.generation, sess.sid, data.items, request_id=data.request_id,
        )

    def detail():
        return (
            f"order_id={created.get('order_id', 'unknown')} table_id={table.id} "
            f"generation={table.generation} cust_sid={sess.sid[:8]}"
        )

    return execute_action(
        request, event="order_placed", parse=parse, action=action,
        ok_path="/orders?placed=1", error_path="/menu", log=logger, detail=detail,
    )


@router.get("/orders")
def my_orders(request: Request, tables: TableSvc, orders: OrderSvc, settings: SettingsSvc):
    sess, table = require_customer(request, tables)
    page = orders.get_customer_orders(table.id, table.generation, sess.sid)
    if not page.orders:
        return redirect_to("/menu", info="No orders yet for this table. Add items and place an order first.")
    return render(request, "orders.html", {
        "orders": page.orders,
        "bill_total_cents": page.bill_total_cents,
        "has_billable_orders": any(order.status != CANCELLED for order in page.orders),
        "table": table,
        "placed": request.query_params.get("placed") == "1",
        "viewer_is_orderer": table.orderer_session_id in (None, sess.sid),
    }, settings=settings.get_settings())


@router.get("/orders/receipt")
def download_table_receipt(request: Request, tables: TableSvc, orders: OrderSvc, settings: SettingsSvc):
    _sess, table = require_customer(request, tables)
    receipt = orders.get_table_receipt(table.id, table.generation)
    return table_receipt_pdf_response(
        receipt, settings.get_settings(), timezone=request.app.state.restaurant_timezone,
    )


@router.get("/orders/{order_id}/receipt")
def download_receipt(request: Request, order_id: int, tables: TableSvc, orders: OrderSvc,
                     settings: SettingsSvc):
    _sess, table = require_customer(request, tables)
    receipt = orders.get_receipt(order_id, table_id=table.id, generation=table.generation)
    return order_receipt_pdf_response(
        receipt, settings.get_settings(), timezone=request.app.state.restaurant_timezone,
    )


@router.post("/orders/{order_id}/items")
def update_order_items(request: Request, order_id: int, tables: TableSvc, orders: OrderSvc,
                       form: dict = Depends(form_dict)):
    sess, table = require_customer(request, tables)
    limited = _order_modify_rate_limit(request, sess, table)
    if limited:
        return limited

    def parse():
        return ItemsUpdateIn(items=form)

    def action(data):
        orders.customer_update_items(
            order_id, table.id, table.generation, sess.sid, data.items,
            expected_version=parse_version(form.get("version")),
        )

    return execute_action(
        request, event="customer_order_items_updated", parse=parse, action=action,
        ok_path="/orders", ok_message="Order updated.", error_path="/orders", log=logger,
        detail=(
            f"order_id={order_id} table_id={table.id} generation={table.generation} "
            f"cust_sid={sess.sid[:8]}"
        ),
    )


@router.post("/orders/{order_id}/items/{item_id}/delete")
def delete_order_item(request: Request, order_id: int, item_id: int, tables: TableSvc, orders: OrderSvc,
                      version: str | None = Form(None)):
    sess, table = require_customer(request, tables)
    limited = _order_modify_rate_limit(request, sess, table)
    if limited:
        return limited

    def action(_data):
        orders.customer_delete_order_item(
            order_id, table.id, table.generation, sess.sid, item_id,
            expected_version=parse_version(version),
        )

    return execute_action(
        request, event="customer_order_item_deleted", action=action,
        ok_path="/orders", ok_message="Item removed.", error_path="/orders", log=logger,
        detail=(
            f"order_id={order_id} item_id={item_id} table_id={table.id} "
            f"generation={table.generation} cust_sid={sess.sid[:8]}"
        ),
    )
