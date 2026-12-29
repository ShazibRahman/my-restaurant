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
        return redirect_to(admin_url(request, "/settings"), err=first_validation_message(exc))
    try:
        updated = auth.change_password(ctx.admin.id, data.current_password, data.new_password)
    except DomainValidationError as exc:
        return redirect_to(admin_url(request, "/settings"), err=str(exc))
    response = redirect_to(admin_url(request, "/settings"), ok="Password changed. Other devices were signed out.")
    AdminSession.issue(request, response, updated)
    return response


@router.post("/settings")
def admin_settings_save(request: Request, ctx: AdminCtx, settings: SettingsSvc,
                        currency_code: str = Form(""), currency_symbol: str = Form(""),
                        public_base_url: str = Form("")):
    try:
        data = SettingsIn(currency_code=currency_code, currency_symbol=currency_symbol,
                          public_base_url=public_base_url)
    except PydanticValidationError as exc:
        return redirect_to(admin_url(request, "/settings"), err=first_validation_message(exc))
    settings.save_settings(data)
    return redirect_to(admin_url(request, "/settings"), ok="Currency updated.")
