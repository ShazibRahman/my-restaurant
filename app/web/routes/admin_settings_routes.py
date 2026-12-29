import logging

from fastapi import APIRouter, Form, Request
from pydantic import ValidationError as PydanticValidationError

from ...backend.exceptions import DomainValidationError
from ...backend.schemas import PasswordChangeIn, SettingsIn
from ..dependencies import (
    admin_url,
    AdminAuthSvc,
    AdminCtx,
    SettingsSvc,
    first_validation_message,
    redirect_to,
    render_admin,
)
from ..admin_session import AdminSession

router = APIRouter()
logger = logging.getLogger("restaurant.auth")


@router.get("/settings")
def admin_settings(request: Request, ctx: AdminCtx):
    return render_admin(request, ctx, "admin_settings.html", {"settings": ctx.settings})


@router.post("/settings/password")
def admin_password_change(request: Request, ctx: AdminCtx, auth: AdminAuthSvc,
                          current_password: str = Form(""), new_password: str = Form(""),
                          confirm_password: str = Form("")):
    try:
        data = PasswordChangeIn(current_password=current_password, new_password=new_password,
                                 confirm_password=confirm_password)
    except PydanticValidationError as exc:
        logger.warning("password_change_rejected user=%r ip=%s",
                       ctx.admin.username, request.client.host if request.client else "unknown")
        return redirect_to(admin_url(request, "/settings"), err=first_validation_message(exc))
    try:
        updated = auth.change_password(ctx.admin.id, data.current_password, data.new_password)
    except DomainValidationError as exc:
        logger.warning("password_change_failed user=%r ip=%s error=%s",
                       ctx.admin.username, request.client.host if request.client else "unknown", exc)
        return redirect_to(admin_url(request, "/settings"), err=str(exc))
    logger.info("password_changed user=%r ip=%s",
                ctx.admin.username, request.client.host if request.client else "unknown")
    response = redirect_to(admin_url(request, "/settings"), ok="Password changed. Other devices were signed out.")
    AdminSession.issue(request, response, updated)
    return response


@router.post("/settings")
def admin_settings_save(request: Request, ctx: AdminCtx, settings: SettingsSvc,
                        currency_code: str = Form(""), currency_symbol: str = Form("")):
    try:
        data = SettingsIn(currency_code=currency_code, currency_symbol=currency_symbol)
    except PydanticValidationError as exc:
        logger.warning("settings_update_rejected admin=%r error=%s",
                       ctx.admin.username, first_validation_message(exc))
        return redirect_to(admin_url(request, "/settings"), err=first_validation_message(exc))
    settings.save_settings(data)
    logger.info("settings_updated admin=%r currency_code=%s currency_symbol=%r",
                ctx.admin.username, data.currency_code, data.currency_symbol)
    return redirect_to(admin_url(request, "/settings"), ok="Currency updated.")
