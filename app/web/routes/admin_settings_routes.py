import logging

from fastapi import APIRouter, Form, Request

from ...backend.schemas import PasswordChangeIn, SettingsIn
from ..admin_session import AdminSession
from ..dependencies import (
    admin_url,
    AdminAuthSvc,
    AdminCtx,
    SettingsSvc,
)
from ..form_action import execute_action
from ..rendering import render_admin

router = APIRouter()
logger = logging.getLogger("restaurant.auth")


@router.get("/settings")
def admin_settings(request: Request, ctx: AdminCtx):
    return render_admin(request, ctx, "admin_settings.html", {"settings": ctx.settings})


@router.post("/settings/password")
def admin_password_change(request: Request, ctx: AdminCtx, auth: AdminAuthSvc,
                          current_password: str = Form(""), new_password: str = Form(""),
                          confirm_password: str = Form("")):
    path = admin_url(request, "/settings")
    updated = {}

    def parse():
        return PasswordChangeIn(
            current_password=current_password, new_password=new_password,
            confirm_password=confirm_password,
        )

    def action(data):
        updated["user"] = auth.change_password(
            ctx.admin.id, data.current_password, data.new_password,
        )

    response = execute_action(
        request, event="password_changed", parse=parse, action=action,
        ok_path=path, ok_message="Password changed. Other devices were signed out.",
        error_path=path, actor=ctx.admin.username, log=logger,
        action_error_event="password_change_failed",
    )
    if "user" in updated:
        AdminSession.issue(request, response, updated["user"])
    return response


@router.post("/settings")
def admin_settings_save(request: Request, ctx: AdminCtx, settings: SettingsSvc,
                        currency_code: str = Form(""), currency_symbol: str = Form("")):
    path = admin_url(request, "/settings")

    def parse():
        return SettingsIn(currency_code=currency_code, currency_symbol=currency_symbol)

    def action(data):
        settings.save_settings(data)

    return execute_action(
        request, event="settings_updated", parse=parse, action=action,
        ok_path=path, ok_message="Currency updated.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )
