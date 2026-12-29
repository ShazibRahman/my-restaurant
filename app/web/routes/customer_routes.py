"""Customer-facing HTTP routes."""

import logging
import secrets

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import PlainTextResponse, RedirectResponse, Response
from pydantic import ValidationError as PydanticValidationError

from ...backend.exceptions import ConflictError, DomainValidationError
from ...backend.schemas import CartOrderIn, ItemsUpdateIn
from ..dependencies import (
    MenuSvc,
    OrderSvc,
    SettingsSvc,
    TableSvc,
    customer_session,
    first_validation_message,
    form_dict,
    order_receipt_pdf_response,
    parse_version,
    redirect_to,
    render,
    require_customer,
    table_receipt_pdf_response,
)
from ..customer_session import CustomerSession

router = APIRouter()
logger = logging.getLogger("restaurant.orders")


def _base_url(request: Request) -> str:
    base = getattr(request.app.state, "public_base_url", None)
    if base:
        return base.rstrip("/")
    return str(request.base_url).rstrip("/")


@router.get("/robots.txt", response_class=PlainTextResponse)
def robots_txt(request: Request):
    base = _base_url(request)
    return PlainTextResponse(
        f"User-agent: *\nAllow: /\nSitemap: {base}/sitemap.xml\n",
        media_type="text/plain",
    )


@router.get("/sitemap.xml")
def sitemap_xml(request: Request):
    base = _base_url(request)
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"  <url><loc>{base}/</loc><changefreq>weekly</changefreq><priority>1.0</priority></url>\n"
        "</urlset>\n"
    )
    return Response(content=body, media_type="application/xml")


@router.get("/")
def landing(request: Request, tables: TableSvc, orders: OrderSvc):
    sess = customer_session(request)
    if sess is not None and tables.get_current(sess.table_id, sess.generation) is not None:
        return RedirectResponse("/menu", status_code=303)
    return render(request, orders.session, "landing.html")


@router.get("/t/{token}")
def scan_table(request: Request, token: str, tables: TableSvc, orders: OrderSvc):
    client_ip = request.client.host if request.client else "unknown"
    table = tables.get_by_token(token)
    if table is None:
        logger.warning("%s - qr_scan_invalid", client_ip)
        return render(
            request, orders.session, "error.html",
            {"message": "That QR code is not valid. Please ask staff for help."}, status_code=404,
        )
    logger.info("%s - table_scanned table_id=%s generation=%s",
                client_ip, table.id, table.generation)
    existing = customer_session(request)
    sid = existing.sid if existing is not None else secrets.token_hex(16)
    response = RedirectResponse("/menu", status_code=303)
    CustomerSession.issue(request, response, sid, table.id, table.generation)
    return response


@router.get("/menu")
def menu(request: Request, tables: TableSvc, menus: MenuSvc, orders: OrderSvc):
    sess, table = require_customer(request, tables)
    page = orders.get_customer_orders(table.id, table.generation, sess.sid)
    return render(request, orders.session, "menu.html", {
        "menu": menus.get_menu(include_hidden=False),
        "table": table,
        "is_orderer": table.orderer_session_id in (None, sess.sid),
        "table_has_orders": bool(page.orders),
    })


@router.post("/orders")
def place_order(request: Request, tables: TableSvc, orders: OrderSvc, cart: str = Form(...),
                request_id: str = Form("")):
    sess, table = require_customer(request, tables)
    client_ip = request.client.host if request.client else "unknown"
    try:
        parsed = CartOrderIn(items=cart, request_id=request_id)
    except PydanticValidationError as exc:
        logger.warning("%s - order_place_rejected table_id=%s generation=%s error=%s",
                       client_ip, table.id, table.generation, first_validation_message(exc))
        return redirect_to("/menu", err=first_validation_message(exc))
    try:
        orders.place_order(table.id, table.generation, sess.sid, parsed.items,
                           request_id=parsed.request_id)
    except (ConflictError, DomainValidationError) as exc:
        logger.warning("%s - order_place_rejected table_id=%s generation=%s error=%s",
                       client_ip, table.id, table.generation, exc)
        return redirect_to("/menu", err=str(exc))
    logger.info(
        "%s - order_placed table_id=%s generation=%s",
        client_ip, table.id, table.generation,
    )
    return redirect_to("/orders", placed="1")


@router.get("/orders")
def my_orders(request: Request, tables: TableSvc, orders: OrderSvc):
    sess, table = require_customer(request, tables)
    page = orders.get_customer_orders(table.id, table.generation, sess.sid)
    if not page.orders:
        return redirect_to("/menu", info="No orders yet for this table. Add items and place an order first.")
    return render(request, orders.session, "orders.html", {
        "orders": page.orders,
        "bill_total_cents": page.bill_total_cents,
        "has_billable_orders": any(order.status != "cancelled" for order in page.orders),
        "table": table,
        "placed": request.query_params.get("placed") == "1",
        "viewer_is_orderer": table.orderer_session_id in (None, sess.sid),
    })


@router.get("/orders/receipt")
def download_table_receipt(request: Request, tables: TableSvc, orders: OrderSvc, settings: SettingsSvc):
    _sess, table = require_customer(request, tables)
    receipt = orders.get_table_receipt(table.id, table.generation)
    return table_receipt_pdf_response(receipt, settings.get_settings())


@router.get("/orders/{order_id}/receipt")
def download_receipt(request: Request, order_id: int, tables: TableSvc, orders: OrderSvc,
                     settings: SettingsSvc):
    _sess, table = require_customer(request, tables)
    receipt = orders.get_receipt(order_id, table_id=table.id, generation=table.generation)
    return order_receipt_pdf_response(receipt, settings.get_settings())


@router.post("/orders/{order_id}/items")
def update_order_items(request: Request, order_id: int, tables: TableSvc, orders: OrderSvc,
                       form: dict = Depends(form_dict)):
    sess, table = require_customer(request, tables)
    client_ip = request.client.host if request.client else "unknown"
    try:
        parsed = ItemsUpdateIn(items=form)
    except PydanticValidationError as exc:
        logger.warning("%s - customer_order_items_rejected order_id=%s table_id=%s error=%s",
                       client_ip, order_id, table.id, first_validation_message(exc))
        return redirect_to("/orders", err=first_validation_message(exc))
    try:
        orders.customer_update_items(order_id, table.id, table.generation, sess.sid, parsed.items,
                                     expected_version=parse_version(form.get("version")))
    except (ConflictError, DomainValidationError) as exc:
        logger.warning("%s - customer_order_items_rejected order_id=%s table_id=%s error=%s",
                       client_ip, order_id, table.id, exc)
        return redirect_to("/orders", err=str(exc))
    logger.info("%s - customer_order_items_updated order_id=%s table_id=%s",
                client_ip, order_id, table.id)
    return redirect_to("/orders", ok="Order updated.")


@router.post("/orders/{order_id}/items/{item_id}/delete")
def delete_order_item(request: Request, order_id: int, item_id: int, tables: TableSvc, orders: OrderSvc,
                      version: str | None = Form(None)):
    sess, table = require_customer(request, tables)
    client_ip = request.client.host if request.client else "unknown"
    try:
        orders.customer_delete_order_item(order_id, table.id, table.generation, sess.sid, item_id,
                                          expected_version=parse_version(version))
    except (ConflictError, DomainValidationError) as exc:
        logger.warning("%s - customer_order_item_delete_rejected order_id=%s item_id=%s table_id=%s error=%s",
                       client_ip, order_id, item_id, table.id, exc)
        return redirect_to("/orders", err=str(exc))
    logger.info("%s - customer_order_item_deleted order_id=%s item_id=%s table_id=%s",
                client_ip, order_id, item_id, table.id)
    return redirect_to("/orders", ok="Item removed.")
