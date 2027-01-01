import logging

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import Response

from ...backend.exceptions import DomainValidationError
from ...backend.schemas import AdminLiveOut, ItemsUpdateIn, StatusIn
from ..dependencies import (
    admin_url,
    AdminBoardSvc,
    AdminCtx,
    MenuSvc,
    NotificationSvc,
    OrderSvc,
    form_dict,
    parse_version,
    require_permission,
)
from ..form_action import execute_action
from ..pdf import order_receipt_pdf_response
from ..rendering import render_admin

router = APIRouter()
logger = logging.getLogger("restaurant.orders")


@router.get("/orders", dependencies=[Depends(require_permission("orders:view"))])
def admin_orders(request: Request, ctx: AdminCtx, boards: AdminBoardSvc):
    view = boards.page(ctx.admin.id)
    return render_admin(request, ctx, "admin_orders.html", {
        "active_orders": view.active_orders,
        "recent_finished": view.recent_finished,
        "tables": view.tables,
        "live_revision": view.live.revision,
    })


@router.get("/orders/live", dependencies=[Depends(require_permission("orders:view"))])
def admin_orders_live(ctx: AdminCtx, boards: AdminBoardSvc) -> AdminLiveOut:
    return boards.live(ctx.admin.id)


@router.post("/notifications/read", dependencies=[Depends(require_permission("orders:view"))])
def admin_notifications_read(ctx: AdminCtx, notifications: NotificationSvc):
    notifications.mark_all_read(ctx.admin.id)
    return Response(status_code=204)


@router.post("/orders/{order_id}/status", dependencies=[Depends(require_permission("orders:edit"))])
def admin_order_status(request: Request, ctx: AdminCtx, order_id: int, orders: OrderSvc,
                       new_status: str = Form(...), version: str | None = Form(None)):
    path = admin_url(request, "/orders")

    parsed = {}

    def parse():
        data = StatusIn(status=new_status)
        parsed["status"] = data.status
        return data

    def action(data):
        orders.set_status(order_id, data.status, expected_version=parse_version(version))

    def detail():
        if "status" in parsed:
            return f"order_id={order_id} status={parsed['status']!r}"
        return f"order_id={order_id}"

    return execute_action(
        request, event="order_status_changed", parse=parse, action=action,
        ok_path=path, ok_message="Order updated.", actor=ctx.admin.username, log=logger,
        detail=detail,
    )


@router.get("/orders/{order_id}/receipt", dependencies=[Depends(require_permission("orders:view"))])
def admin_order_receipt(request: Request, ctx: AdminCtx, order_id: int, orders: OrderSvc):
    return order_receipt_pdf_response(
        orders.get_receipt(order_id), ctx.settings, inline=True,
        timezone=request.app.state.restaurant_timezone,
    )


@router.post("/orders/{order_id}/items/add", dependencies=[Depends(require_permission("orders:edit"))])
def admin_order_item_add(request: Request, ctx: AdminCtx, order_id: int, orders: OrderSvc,
                         item_id: int | None = Form(None), qty: int | None = Form(None),
                         add_item_id: int | None = Form(None), add_qty: int | None = Form(None),
                         version: str | None = Form(None), reason: str = Form("")):
    path = admin_url(request, f"/orders/{order_id}/edit")
    resolved_item = add_item_id if add_item_id is not None else item_id
    resolved_qty = add_qty if add_qty is not None else (qty if qty is not None else 1)

    def action(_data):
        if resolved_item is None:
            raise DomainValidationError("Choose an item to add.")
        orders.admin_update_items(
            order_id, {resolved_item: resolved_qty},
            expected_version=parse_version(version), reason=reason,
        )

    return execute_action(
        request, event="order_item_added", action=action,
        ok_path=path, ok_message="Item added.", error_path=path, actor=ctx.admin.username,
        log=logger,
        detail=(
            f"order_id={order_id} item_id={resolved_item} qty={resolved_qty} "
            f"has_reason={bool(reason.strip())}"
        ),
    )


@router.post("/orders/{order_id}/items/{item_id}/delete", dependencies=[Depends(require_permission("orders:edit"))])
def admin_order_item_delete(request: Request, ctx: AdminCtx, order_id: int, item_id: int,
                            orders: OrderSvc, version: str | None = Form(None),
                            reason: str = Form("")):
    path = admin_url(request, f"/orders/{order_id}/edit")

    def action(_data):
        orders.admin_delete_order_item(
            order_id, item_id, expected_version=parse_version(version), reason=reason,
        )

    return execute_action(
        request, event="order_item_deleted", action=action,
        ok_path=path, ok_message="Item deleted.", error_path=path, actor=ctx.admin.username,
        log=logger,
        detail=(
            f"order_id={order_id} item_id={item_id} has_reason={bool(reason.strip())}"
        ),
    )


@router.get("/orders/{order_id}/edit", dependencies=[Depends(require_permission("orders:view"))])
def admin_order_edit(request: Request, ctx: AdminCtx, order_id: int, menus: MenuSvc,
                     orders: OrderSvc):
    order = orders.get_admin_order(order_id)
    menu_tree = menus.get_menu(include_hidden=True)
    menu_ids = {it.id for c in menu_tree for it in c.items}
    existing_ids = {ln.item_id for ln in order.lines if ln.item_id is not None}
    return render_admin(request, ctx, "admin_order_edit.html", {
        "order": order, "menu": menu_tree, "menu_ids": menu_ids, "existing_ids": existing_ids,
        "editable_line_count": len([ln for ln in order.lines if ln.item_id is not None]),
    })


@router.post("/orders/{order_id}/items", dependencies=[Depends(require_permission("orders:edit"))])
def admin_order_items(request: Request, ctx: AdminCtx, order_id: int, orders: OrderSvc,
                      form: dict = Depends(form_dict)):
    path = admin_url(request, f"/orders/{order_id}/edit")

    def parse():
        return ItemsUpdateIn(items=form)

    def action(data):
        orders.admin_update_items(
            order_id, data.items,
            expected_version=parse_version(form.get("version")),
            reason=form.get("reason", ""),
        )

    return execute_action(
        request, event="order_items_saved", parse=parse, action=action,
        ok_path=path, ok_message="Order items saved.", error_path=path,
        actor=ctx.admin.username, log=logger,
        detail=(
            f"order_id={order_id} has_reason={bool(str(form.get('reason', '')).strip())}"
        ),
    )
