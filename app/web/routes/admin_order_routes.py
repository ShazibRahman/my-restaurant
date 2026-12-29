import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response
from pydantic import ValidationError as PydanticValidationError

from ...backend.exceptions import ConflictError, DomainValidationError
from ...backend.schemas import AdminLiveOut, ItemsUpdateIn, StatusIn
from ..dependencies import (
    admin_url,
    AdminBoardSvc,
    AdminCtx,
    MenuSvc,
    NotificationSvc,
    OrderSvc,
    first_validation_message,
    form_dict,
    order_receipt_pdf_response,
    parse_version,
    redirect_to,
    render_admin,
)

router = APIRouter()
logger = logging.getLogger("restaurant.orders")


@router.get("/orders")
def admin_orders(request: Request, ctx: AdminCtx, boards: AdminBoardSvc):
    view = boards.page()
    return render_admin(request, ctx, "admin_orders.html", {
        "active_orders": view.active_orders,
        "recent_finished": view.recent_finished,
        "tables": view.tables,
        "live_revision": view.live.revision,
    })


@router.get("/orders/live")
def admin_orders_live(ctx: AdminCtx, boards: AdminBoardSvc) -> AdminLiveOut:
    return boards.live()


@router.post("/notifications/read")
def admin_notifications_read(ctx: AdminCtx, notifications: NotificationSvc):
    notifications.mark_all_read()
    return Response(status_code=204)


@router.post("/orders/{order_id}/status")
def admin_order_status(request: Request, ctx: AdminCtx, order_id: int, orders: OrderSvc,
                       new_status: str = Form(...), version: str | None = Form(None)):
    client_ip = request.client.host if request.client else "unknown"
    try:
        parsed = StatusIn(status=new_status)
    except PydanticValidationError as exc:
        logger.warning("%s - order_status_rejected order_id=%s admin=%r error=%s",
                       client_ip, order_id, ctx.admin.username, first_validation_message(exc))
        return redirect_to(admin_url(request, "/orders"), err=first_validation_message(exc))
    try:
        orders.set_status(order_id, parsed.status, expected_version=parse_version(version))
    except (ConflictError, DomainValidationError) as exc:
        logger.warning("%s - order_status_rejected order_id=%s admin=%r error=%s",
                       client_ip, order_id, ctx.admin.username, exc)
        return redirect_to(admin_url(request, "/orders"), err=str(exc))
    logger.info(
        "%s - order_status_changed order_id=%s status=%s admin=%r",
        client_ip, order_id, parsed.status, ctx.admin.username,
    )
    return redirect_to(admin_url(request, "/orders"), ok="Order updated.")


@router.get("/orders/{order_id}/receipt")
def admin_order_receipt(request: Request, ctx: AdminCtx, order_id: int, orders: OrderSvc):
    return order_receipt_pdf_response(orders.get_receipt(order_id), ctx.settings, inline=True)


@router.post("/orders/{order_id}/items/add")
def admin_order_item_add(request: Request, ctx: AdminCtx, order_id: int, orders: OrderSvc,
                         item_id: int = Form(...), qty: int = Form(1),
                         version: str | None = Form(None), reason: str = Form("")):
    client_ip = request.client.host if request.client else "unknown"
    try:
        orders.admin_update_items(order_id, {item_id: qty}, expected_version=parse_version(version),
                                  reason=reason)
    except (ConflictError, DomainValidationError) as exc:
        logger.warning("%s - order_item_add_rejected order_id=%s item_id=%s admin=%r error=%s",
                       client_ip, order_id, item_id, ctx.admin.username, exc)
        return redirect_to(admin_url(request, f"/orders/{order_id}/edit"), err=str(exc))
    logger.info("%s - order_item_added order_id=%s item_id=%s qty=%s admin=%r",
                client_ip, order_id, item_id, qty, ctx.admin.username)
    return redirect_to(admin_url(request, f"/orders/{order_id}/edit"), ok="Item added.")


@router.post("/orders/{order_id}/items/{item_id}/delete")
def admin_order_item_delete(request: Request, ctx: AdminCtx, order_id: int, item_id: int,
                            orders: OrderSvc, version: str | None = Form(None),
                            reason: str = Form("")):
    client_ip = request.client.host if request.client else "unknown"
    try:
        orders.admin_delete_order_item(order_id, item_id, expected_version=parse_version(version),
                                       reason=reason)
    except (ConflictError, DomainValidationError) as exc:
        logger.warning("%s - order_item_delete_rejected order_id=%s item_id=%s admin=%r error=%s",
                       client_ip, order_id, item_id, ctx.admin.username, exc)
        return redirect_to(admin_url(request, f"/orders/{order_id}/edit"), err=str(exc))
    logger.info("%s - order_item_deleted order_id=%s item_id=%s admin=%r",
                client_ip, order_id, item_id, ctx.admin.username)
    return redirect_to(admin_url(request, f"/orders/{order_id}/edit"), ok="Item deleted.")


@router.get("/orders/{order_id}/edit")
def admin_order_edit(request: Request, ctx: AdminCtx, order_id: int, menus: MenuSvc,
                     orders: OrderSvc):
    order = orders.get_admin_order(order_id)
    menu_tree = menus.get_menu(include_hidden=True)
    menu_ids = {it.id for c in menu_tree for it in c.items}
    existing_ids = {ln.item_id for ln in order.lines if ln.item_id is not None}
    return render_admin(request, ctx, "admin_order_edit.html", {
        "order": order, "menu": menu_tree, "menu_ids": menu_ids, "existing_ids": existing_ids,
    })


@router.post("/orders/{order_id}/items")
def admin_order_items(request: Request, ctx: AdminCtx, order_id: int, orders: OrderSvc,
                      form: dict = Depends(form_dict)):
    client_ip = request.client.host if request.client else "unknown"
    try:
        parsed = ItemsUpdateIn(items=form)
    except PydanticValidationError as exc:
        logger.warning("%s - order_items_save_rejected order_id=%s admin=%r error=%s",
                       client_ip, order_id, ctx.admin.username, first_validation_message(exc))
        return redirect_to(admin_url(request, f"/orders/{order_id}/edit"), err=first_validation_message(exc))
    try:
        orders.admin_update_items(order_id, parsed.items, expected_version=parse_version(form.get("version")),
                                  reason=form.get("reason", ""))
    except (ConflictError, DomainValidationError) as exc:
        logger.warning("%s - order_items_save_rejected order_id=%s admin=%r error=%s",
                       client_ip, order_id, ctx.admin.username, exc)
        return redirect_to(admin_url(request, f"/orders/{order_id}/edit"), err=str(exc))
    logger.info("%s - order_items_saved order_id=%s items=%s admin=%r",
                client_ip, order_id, len(parsed.items), ctx.admin.username)
    return redirect_to(admin_url(request, "/orders"), ok="Order items saved.")
