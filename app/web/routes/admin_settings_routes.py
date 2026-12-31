import logging

from fastapi import APIRouter, Depends, Form, Request

from ...backend.schemas import PasswordChangeIn, SettingsIn
from ..admin_session import AdminSession
from ..dependencies import (
    admin_url,
    AdminAuthSvc,
    AdminCtx,
    SettingsSvc,
    require_permission,
    require_super_admin,
)
from ..form_action import execute_action
from ..rendering import render_admin

router = APIRouter()
logger = logging.getLogger("restaurant.auth")


@router.get("/settings", dependencies=[Depends(require_permission("settings:view"))])
def admin_settings(request: Request, ctx: AdminCtx):
    return render_admin(request, ctx, "admin_settings.html", {"settings": ctx.settings})


@router.post("/settings/password", dependencies=[Depends(require_super_admin)])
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
        request_client = request.client.host if request.client else None
        updated["user"] = auth.change_password(
            ctx.admin.id, data.current_password, data.new_password,
            client_ip=request_client, user_agent=request.headers.get("user-agent"),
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


@router.post("/settings", dependencies=[Depends(require_permission("settings:edit"))])
def admin_settings_save(request: Request, ctx: AdminCtx, settings: SettingsSvc,
                        currency_code: str = Form(""), currency_symbol: str = Form("")):
    path = admin_url(request, "/settings")

    parsed = {}

    def parse():
        data = SettingsIn(currency_code=currency_code, currency_symbol=currency_symbol)
        parsed["currency_code"] = data.currency_code
        return data

    def action(data):
        settings.save_settings(data)

    def detail():
        return f"currency_code={parsed.get('currency_code', 'unknown')}"

    return execute_action(
        request, event="settings_updated", parse=parse, action=action,
        ok_path=path, ok_message="Currency updated.", error_path=path,
        actor=ctx.admin.username, log=logger, detail=detail,
    )
