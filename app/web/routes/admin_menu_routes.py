import logging

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import PlainTextResponse
from pydantic import ValidationError as PydanticValidationError

from ...backend.exceptions import DomainValidationError
from ...backend.media import ImageStore
from ...backend.schemas import CategoryIn, ItemIn
from ..dependencies import (
    admin_url,
    AdminCtx,
    MenuSvc,
    redirect_to,
    require_permission,
)
from ..form_action import execute_action, run_action
from ..rendering import render_admin

router = APIRouter()
logger = logging.getLogger("restaurant.menu")


@router.get("/menu", dependencies=[Depends(require_permission("menu:view"))])
def admin_menu(request: Request, ctx: AdminCtx, menus: MenuSvc):
    return render_admin(request, ctx, "admin_menu.html", {
        "menu": menus.get_menu(include_hidden=True),
    })


def _category_form(name: str, sort_order: str, is_active: bool) -> CategoryIn:
    try:
        order = int(sort_order or 0)
    except (TypeError, ValueError):
        raise DomainValidationError("Sort order must be a whole number.") from None
    return CategoryIn(name=name, sort_order=order, is_active=is_active)


@router.post("/categories", dependencies=[Depends(require_permission("menu:create"))])
def admin_category_create(request: Request, ctx: AdminCtx, menus: MenuSvc,
                          name: str = Form(""), sort_order: str = Form("0"),
                          is_active: bool = Form(False)):
    path = admin_url(request, "/menu")

    created = {}

    def parse():
        return _category_form(name, sort_order, is_active)

    def action(data):
        created["category_id"] = menus.save_category(data)

    def detail():
        return f"category_id={created.get('category_id', 'unknown')} name={name!r}"

    return execute_action(
        request, event="menu_category_created", parse=parse, action=action,
        ok_path=path, ok_message="Category added.", error_path=path,
        actor=ctx.admin.username, log=logger, rejected_event="menu_category_create_rejected",
        detail=detail,
    )


@router.post("/categories/{category_id}/update", dependencies=[Depends(require_permission("menu:edit"))])
def admin_category_update(request: Request, ctx: AdminCtx, category_id: int, menus: MenuSvc,
                          name: str = Form(""), sort_order: str = Form("0"),
                          is_active: bool = Form(False)):
    path = admin_url(request, "/menu")

    def parse():
        return _category_form(name, sort_order, is_active)

    def action(data):
        menus.save_category(data, category_id=category_id)

    return execute_action(
        request, event="menu_category_updated", parse=parse, action=action,
        ok_path=path, ok_message="Category updated.", error_path=path,
        actor=ctx.admin.username, log=logger, rejected_event="menu_category_update_rejected",
        detail=f"category_id={category_id} name={name!r}",
    )


@router.post("/categories/{category_id}/delete", dependencies=[Depends(require_permission("menu:delete"))])
def admin_category_delete(request: Request, ctx: AdminCtx, category_id: int, menus: MenuSvc):
    path = admin_url(request, "/menu")

    def action(_data):
        menus.delete_category(category_id)

    return execute_action(
        request, event="menu_category_deleted", action=action,
        ok_path=path, ok_message="Category deleted.", error_path=path,
        actor=ctx.admin.username, log=logger,
        detail=f"category_id={category_id}",
    )


def _handle_item_save(request: Request, ctx: AdminCtx, menus: MenuSvc, item_id: int | None,
                      category_id: int, name: str, description: str, price: str,
                      is_veg: bool, is_available: bool, remove_image: bool,
                      image: UploadFile | None):
    action_name = "update" if item_id is not None else "create"
    path = admin_url(request, "/menu")
    saved = {}
    has_image = image is not None and bool(getattr(image, "filename", None))

    def parse():
        return ItemIn(
            category_id=category_id, name=name, description=description,
            price=price, is_veg=is_veg, is_available=is_available,
        )

    def action(data):
        image_data = None
        if image is not None and getattr(image, "filename", None):
            image_data = image.file.read(ImageStore.MAX_IMAGE_BYTES + 1)
        saved["item_id"] = menus.save_item(
            data, item_id=item_id, image_data=image_data, clear_image=remove_image,
        )

    def detail():
        resolved_id = saved.get("item_id", item_id if item_id is not None else "unknown")
        return (
            f"item_id={resolved_id} category_id={category_id} "
            f"image_present={has_image} clear_image={remove_image}"
        )

    ok, outcome = run_action(
        request, event="menu_item_saved", parse=parse, action=action,
        actor=ctx.admin.username, log=logger,
        rejected_event=f"menu_item_{action_name}_rejected",
        failure_event=f"menu_item_{action_name}_failed",
        failure_exceptions=(RuntimeError,),
        detail=detail,
    )
    if not ok:
        exc, _stage, message = outcome
        if isinstance(exc, RuntimeError):
            return PlainTextResponse(message, status_code=502)
        if isinstance(exc, ValueError) and not isinstance(
            exc, (PydanticValidationError, DomainValidationError)
        ):
            return PlainTextResponse(message, status_code=400)
        return redirect_to(path, err=message)
    return redirect_to(path, ok="Menu item saved.")


@router.post("/items", dependencies=[Depends(require_permission("menu:create"))])
def admin_item_create(request: Request, ctx: AdminCtx, menus: MenuSvc,
                      category_id: int = Form(0), name: str = Form(""),
                      description: str = Form(""), price: str = Form(""),
                      is_veg: bool = Form(False), is_available: bool = Form(False),
                      image: UploadFile | None = File(None)):
    return _handle_item_save(request, ctx, menus, None, category_id, name, description,
                             price, is_veg, is_available, False, image)


@router.post("/items/{item_id}/update", dependencies=[Depends(require_permission("menu:edit"))])
def admin_item_update(request: Request, ctx: AdminCtx, item_id: int, menus: MenuSvc,
                      category_id: int = Form(0), name: str = Form(""),
                      description: str = Form(""), price: str = Form(""),
                      is_veg: bool = Form(False), is_available: bool = Form(False),
                      remove_image: bool = Form(False),
                      image: UploadFile | None = File(None)):
    return _handle_item_save(request, ctx, menus, item_id, category_id, name, description,
                             price, is_veg, is_available, remove_image, image)


@router.post("/items/{item_id}/delete", dependencies=[Depends(require_permission("menu:delete"))])
def admin_item_delete(request: Request, ctx: AdminCtx, item_id: int, menus: MenuSvc):
    path = admin_url(request, "/menu")

    def action(_data):
        menus.delete_item(item_id)

    return execute_action(
        request, event="menu_item_deleted", action=action,
        ok_path=path, ok_message="Menu item deleted.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )
