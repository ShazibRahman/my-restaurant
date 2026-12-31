import logging

from fastapi import APIRouter, Depends, Form, Request

from ...backend.media import QrService
from ...backend.schemas import TableIn
from ..dependencies import (
    admin_url,
    AdminCtx,
    OrderSvc,
    TableSvc,
    parse_version,
    require_permission,
    safe_return_to,
)
from ..form_action import execute_action
from ..pdf import table_receipt_pdf_response
from ..rendering import render_admin

router = APIRouter()
logger = logging.getLogger("restaurant.tables")


@router.get("/tables", dependencies=[Depends(require_permission("tables:view"))])
def admin_tables(request: Request, ctx: AdminCtx, tables: TableSvc):
    return render_admin(request, ctx, "admin_tables.html", {
        "tables": tables.list_tables(),
        "public_base_url": request.app.state.public_base_url,
    })


@router.post("/tables", dependencies=[Depends(require_permission("tables:create"))])
def admin_table_create(request: Request, ctx: AdminCtx, tables: TableSvc, name: str = Form("")):
    path = admin_url(request, "/tables")

    created = {}

    def parse():
        return TableIn(name=name)

    def action(data):
        created["table_id"] = tables.create_table(data)

    def detail():
        return f"table_id={created.get('table_id', 'unknown')} name={name!r}"

    return execute_action(
        request, event="table_created", parse=parse, action=action,
        ok_path=path, ok_message="Table added.", error_path=path, actor=ctx.admin.username,
        log=logger, detail=detail,
    )


@router.post("/tables/{table_id}/reset-orderer", dependencies=[Depends(require_permission("tables:edit"))])
def admin_table_reset_orderer(request: Request, ctx: AdminCtx, table_id: int, tables: TableSvc,
                              return_to: str = Form(""), generation: str | None = Form(None)):
    target = safe_return_to(request, return_to)
    expected = parse_version(generation)

    def action(_data):
        tables.reset_orderer(table_id, expected_generation=expected)

    return execute_action(
        request, event="table_orderer_reset", action=action,
        ok_path=target, ok_message="Table orderer reset.", error_path=target,
        actor=ctx.admin.username, log=logger,
        detail=f"table_id={table_id} expected_generation={expected}",
    )


@router.post("/tables/{table_id}/close", dependencies=[Depends(require_permission("tables:edit"))])
def admin_table_close(request: Request, ctx: AdminCtx, table_id: int, tables: TableSvc,
                      return_to: str = Form(""), generation: str | None = Form(None)):
    target = safe_return_to(request, return_to)
    expected = parse_version(generation)

    def action(_data):
        tables.close_table(table_id, expected_generation=expected)

    return execute_action(
        request, event="table_closed", action=action,
        ok_path=target, ok_message="Table closed for a new group.", error_path=target,
        actor=ctx.admin.username, log=logger,
        detail=f"table_id={table_id} expected_generation={expected}",
    )


@router.post("/tables/{table_id}/rotate-qr", dependencies=[Depends(require_permission("tables:edit"))])
def admin_table_rotate_qr(request: Request, ctx: AdminCtx, table_id: int, tables: TableSvc,
                          generation: str | None = Form(None)):
    path = admin_url(request, "/tables")
    expected = parse_version(generation)

    def action(_data):
        tables.rotate_qr(table_id, expected_generation=expected)

    return execute_action(
        request, event="table_qr_rotated", action=action,
        ok_path=path, ok_message="QR rotated — reprint this table's new QR.", error_path=path,
        actor=ctx.admin.username, log=logger,
        detail=f"table_id={table_id} expected_generation={expected}",
    )


@router.get("/tables/{table_id}/receipt", dependencies=[Depends(require_permission("tables:view"))])
def admin_table_receipt(request: Request, ctx: AdminCtx, table_id: int, orders: OrderSvc):
    receipt = orders.get_table_receipt(table_id)
    return table_receipt_pdf_response(
        receipt, ctx.settings, inline=True,
        timezone=request.app.state.restaurant_timezone,
    )


@router.get("/tables/qr", dependencies=[Depends(require_permission("tables:view"))])
def admin_qr_sheet(request: Request, ctx: AdminCtx, tables: TableSvc):
    base = request.app.state.public_base_url or str(request.base_url).rstrip("/")
    cards = []
    for table in tables.list_tables():
        url = f"{base}/t/{table.qr_token}"
        cards.append({"name": table.name, "url": url, "svg": QrService.svg(url), "qr_token": table.qr_token})
    return render_admin(request, ctx, "admin_qr.html", {"cards": cards})
