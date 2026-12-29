import logging

from fastapi import APIRouter, File, Form, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError as PydanticValidationError

from ...backend.exceptions import DomainValidationError
from ...backend.media import ImageStore
from ...backend.schemas import CategoryIn, ItemIn
from ..dependencies import (
    admin_url,
    AdminCtx,
    MenuSvc,
    first_validation_message,
    redirect_to,
    render_admin,
)

router = APIRouter()
logger = logging.getLogger("restaurant.menu")


@router.get("/menu")
def admin_menu(request: Request, ctx: AdminCtx, menus: MenuSvc):
    return render_admin(request, ctx, "admin_menu.html", {
        "menu": menus.get_menu(include_hidden=True),
    })


def _category_form(name: str, sort_order: str, is_active: bool) -> CategoryIn:
    return CategoryIn(name=name, sort_order=int(sort_order or 0), is_active=is_active)


def _category_error(exc) -> str:
    if isinstance(exc, PydanticValidationError):
        return first_validation_message(exc)
    return "Sort order must be a whole number."


@router.post("/categories")
def admin_category_create(request: Request, ctx: AdminCtx, menus: MenuSvc,
                          name: str = Form(""), sort_order: str = Form("0"),
                          is_active: bool = Form(False)):
    client_ip = request.client.host if request.client else "unknown"
    try:
        data = _category_form(name, sort_order, is_active)
    except (PydanticValidationError, ValueError) as exc:
        logger.warning("%s - menu_category_create_rejected admin=%r error=%s",
                       client_ip, ctx.admin.username, _category_error(exc))
        return redirect_to(admin_url(request, "/menu"), err=_category_error(exc))
    category_id = menus.save_category(data)
    logger.info("%s - menu_category_created category_id=%s admin=%r",
                client_ip, category_id, ctx.admin.username)
    return redirect_to(admin_url(request, "/menu"), ok="Category added.")


@router.post("/categories/{category_id}/update")
def admin_category_update(request: Request, ctx: AdminCtx, category_id: int, menus: MenuSvc,
                          name: str = Form(""), sort_order: str = Form("0"),
                          is_active: bool = Form(False)):
    client_ip = request.client.host if request.client else "unknown"
    try:
        data = _category_form(name, sort_order, is_active)
    except (PydanticValidationError, ValueError) as exc:
        logger.warning("%s - menu_category_update_rejected category_id=%s admin=%r error=%s",
                       client_ip, category_id, ctx.admin.username, _category_error(exc))
        return redirect_to(admin_url(request, "/menu"), err=_category_error(exc))
    menus.save_category(data, category_id=category_id)
    logger.info("%s - menu_category_updated category_id=%s admin=%r",
                client_ip, category_id, ctx.admin.username)
    return redirect_to(admin_url(request, "/menu"), ok="Category updated.")


@router.post("/categories/{category_id}/delete")
def admin_category_delete(request: Request, ctx: AdminCtx, category_id: int, menus: MenuSvc):
    client_ip = request.client.host if request.client else "unknown"
    menus.delete_category(category_id)
    logger.info("%s - menu_category_deleted category_id=%s admin=%r",
                client_ip, category_id, ctx.admin.username)
    return redirect_to(admin_url(request, "/menu"), ok="Category deleted.")


def _handle_item_save(request: Request, ctx: AdminCtx, menus: MenuSvc, item_id: int | None,
                      category_id: int, name: str, description: str, price: str,
                      is_veg: bool, is_available: bool, remove_image: bool,
                      image: UploadFile | None):
    action = "update" if item_id is not None else "create"
    client_ip = request.client.host if request.client else "unknown"
    try:
        data = ItemIn(category_id=category_id, name=name, description=description,
                      price=price, is_veg=is_veg, is_available=is_available)
    except PydanticValidationError as exc:
        logger.warning("%s - menu_item_%s_rejected item_id=%s admin=%r error=%s",
                       client_ip, action, item_id, ctx.admin.username, first_validation_message(exc))
        return redirect_to(admin_url(request, "/menu"), err=first_validation_message(exc))
    try:
        image_data = None
        if image is not None and getattr(image, "filename", None):
            image_data = image.file.read(ImageStore.MAX_IMAGE_BYTES + 1)
        saved_id = menus.save_item(data, item_id=item_id, image_data=image_data, clear_image=remove_image)
    except ValueError as exc:
        logger.warning("%s - menu_item_%s_rejected item_id=%s admin=%r error=%s",
                       client_ip, action, item_id, ctx.admin.username, exc)
        return PlainTextResponse(str(exc), status_code=400)
    except RuntimeError as exc:
        logger.warning("%s - menu_item_%s_failed item_id=%s admin=%r error=%s",
                       client_ip, action, item_id, ctx.admin.username, exc)
        return PlainTextResponse(str(exc), status_code=502)
    except DomainValidationError as exc:
        logger.warning("%s - menu_item_%s_rejected item_id=%s admin=%r error=%s",
                       client_ip, action, item_id, ctx.admin.username, exc)
        return redirect_to(admin_url(request, "/menu"), err=str(exc))
    logger.info("%s - menu_item_saved item_id=%s mode=%s admin=%r",
                client_ip, saved_id, action, ctx.admin.username)
    return redirect_to(admin_url(request, "/menu"), ok="Menu item saved.")


@router.post("/items")
def admin_item_create(request: Request, ctx: AdminCtx, menus: MenuSvc,
                      category_id: int = Form(0), name: str = Form(""),
                      description: str = Form(""), price: str = Form(""),
                      is_veg: bool = Form(False), is_available: bool = Form(False),
                      image: UploadFile | None = File(None)):
    return _handle_item_save(request, ctx, menus, None, category_id, name, description,
                             price, is_veg, is_available, False, image)


@router.post("/items/{item_id}/update")
def admin_item_update(request: Request, ctx: AdminCtx, item_id: int, menus: MenuSvc,
                      category_id: int = Form(0), name: str = Form(""),
                      description: str = Form(""), price: str = Form(""),
                      is_veg: bool = Form(False), is_available: bool = Form(False),
                      remove_image: bool = Form(False),
                      image: UploadFile | None = File(None)):
    return _handle_item_save(request, ctx, menus, item_id, category_id, name, description,
                             price, is_veg, is_available, remove_image, image)


@router.post("/items/{item_id}/delete")
def admin_item_delete(request: Request, ctx: AdminCtx, item_id: int, menus: MenuSvc):
    client_ip = request.client.host if request.client else "unknown"
    menus.delete_item(item_id)
    logger.info("%s - menu_item_deleted item_id=%s admin=%r", client_ip, item_id, ctx.admin.username)
    return redirect_to(admin_url(request, "/menu"), ok="Menu item deleted.")
