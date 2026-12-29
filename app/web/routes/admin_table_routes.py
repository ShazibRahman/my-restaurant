import logging

from fastapi import APIRouter, Form, Request
from pydantic import ValidationError as PydanticValidationError

from ...backend.exceptions import ConflictError, DomainValidationError
from ...backend.media import QrService
from ...backend.schemas import TableIn
from ..dependencies import (
    admin_url,
    AdminCtx,
    OrderSvc,
    TableSvc,
    first_validation_message,
    parse_version,
    redirect_to,
    render_admin,
    safe_return_to,
    table_receipt_pdf_response,
)

router = APIRouter()
logger = logging.getLogger("restaurant.tables")


@router.get("/tables")
def admin_tables(request: Request, ctx: AdminCtx, tables: TableSvc):
    return render_admin(request, ctx, "admin_tables.html", {
        "tables": tables.list_tables(),
        "public_base_url": request.app.state.public_base_url,
    })


@router.post("/tables")
def admin_table_create(request: Request, ctx: AdminCtx, tables: TableSvc, name: str = Form("")):
    try:
        data = TableIn(name=name)
    except PydanticValidationError as exc:
        logger.warning("table_create_rejected admin=%r error=%s",
                       ctx.admin.username, first_validation_message(exc))
        return redirect_to(admin_url(request, "/tables"), err=first_validation_message(exc))
    try:
        table_id = tables.create_table(data)
    except DomainValidationError as exc:
        logger.warning("table_create_rejected admin=%r error=%s", ctx.admin.username, exc)
        return redirect_to(admin_url(request, "/tables"), err=str(exc))
    logger.info("table_created table_id=%s admin=%r", table_id, ctx.admin.username)
    return redirect_to(admin_url(request, "/tables"), ok="Table added.")


@router.post("/tables/{table_id}/reset-orderer")
def admin_table_reset_orderer(request: Request, ctx: AdminCtx, table_id: int, tables: TableSvc,
                              return_to: str = Form(""), generation: str | None = Form(None)):
    target = safe_return_to(request, return_to)
    try:
        tables.reset_orderer(table_id, expected_generation=parse_version(generation))
    except ConflictError as exc:
        logger.warning("table_reset_orderer_rejected table_id=%s admin=%r error=%s",
                       table_id, ctx.admin.username, exc)
        return redirect_to(target, err=str(exc))
    logger.info("table_orderer_reset table_id=%s admin=%r", table_id, ctx.admin.username)
    return redirect_to(target, ok="Table orderer reset.")


@router.post("/tables/{table_id}/close")
def admin_table_close(request: Request, ctx: AdminCtx, table_id: int, tables: TableSvc,
                      return_to: str = Form(""), generation: str | None = Form(None)):
    target = safe_return_to(request, return_to)
    try:
        tables.close_table(table_id, expected_generation=parse_version(generation))
    except ConflictError as exc:
        logger.warning("table_close_rejected table_id=%s admin=%r error=%s",
                       table_id, ctx.admin.username, exc)
        return redirect_to(target, err=str(exc))
    logger.info("table_closed table_id=%s admin=%r", table_id, ctx.admin.username)
    return redirect_to(target, ok="Table closed for a new group.")


@router.post("/tables/{table_id}/rotate-qr")
def admin_table_rotate_qr(request: Request, ctx: AdminCtx, table_id: int, tables: TableSvc,
                          generation: str | None = Form(None)):
    try:
        tables.rotate_qr(table_id, expected_generation=parse_version(generation))
    except ConflictError as exc:
        logger.warning("table_rotate_qr_rejected table_id=%s admin=%r error=%s",
                       table_id, ctx.admin.username, exc)
        return redirect_to(admin_url(request, "/tables"), err=str(exc))
    logger.info("table_qr_rotated table_id=%s admin=%r", table_id, ctx.admin.username)
    return redirect_to(admin_url(request, "/tables"), ok="QR rotated — reprint this table's new QR.")


@router.get("/tables/{table_id}/receipt")
def admin_table_receipt(request: Request, ctx: AdminCtx, table_id: int, orders: OrderSvc):
    receipt = orders.get_table_receipt(table_id)
    return table_receipt_pdf_response(receipt, ctx.settings, inline=True)


@router.get("/tables/qr")
def admin_qr_sheet(request: Request, ctx: AdminCtx, tables: TableSvc):
    base = request.app.state.public_base_url or str(request.base_url).rstrip("/")
    cards = []
    for table in tables.list_tables():
        url = f"{base}/t/{table.qr_token}"
        cards.append({"name": table.name, "url": url, "svg": QrService.svg(url), "qr_token": table.qr_token})
    return render_admin(request, ctx, "admin_qr.html", {"cards": cards})
