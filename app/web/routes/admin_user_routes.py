import logging

from fastapi import APIRouter, BackgroundTasks, Depends, Form, Request

from ...backend.schemas import StaffUserIn
from ...backend.services.account_token_service import purpose_for_password_state
from ..account_email_tasks import deliver_account_email
from ..dependencies import (
    admin_url,
    AdminCtx,
    require_permission,
    require_super_admin,
    UserSvc,
)
from ..form_action import execute_action
from ..rendering import render_admin

router = APIRouter()
logger = logging.getLogger("restaurant.users")


def _meta(request: Request):
    return (
        request.client.host if request.client else None,
        request.headers.get("user-agent"),
    )


def _email_ready(request: Request) -> bool:
    return getattr(request.app.state, "email_sender", None) is not None


@router.get("/users", dependencies=[Depends(require_permission("users:view"))])
def admin_users(request: Request, ctx: AdminCtx, users: UserSvc):
    return render_admin(request, ctx, "admin_users.html", {
        "users": users.list_users(ctx.admin),
        "roles": users.assignable_roles(ctx.admin),
    })


@router.post("/users", dependencies=[Depends(require_permission("users:create"))])
def admin_user_create(request: Request, ctx: AdminCtx, users: UserSvc,
                      name: str = Form(""), username: str = Form(""),
                      role_id: int = Form(0)):
    path = admin_url(request, "/users")

    def parse():
        return StaffUserIn(name=name, username=username, role_id=role_id)

    def action(data):
        client_ip, user_agent = _meta(request)
        users.create_user(ctx.admin, data, client_ip=client_ip, user_agent=user_agent)

    return execute_action(
        request, event="user_created", parse=parse, action=action,
        ok_path=path, ok_message="User created (disabled).", error_path=path,
        actor=ctx.admin.username, log=logger,
    )


@router.post("/users/{user_id}/update", dependencies=[Depends(require_permission("users:edit"))])
def admin_user_update(request: Request, ctx: AdminCtx, user_id: int, users: UserSvc,
                      name: str = Form(""), username: str = Form(""),
                      role_id: int = Form(0)):
    path = admin_url(request, "/users")

    def parse():
        return StaffUserIn(name=name, username=username, role_id=role_id)

    def action(data):
        client_ip, user_agent = _meta(request)
        users.update_user(
            ctx.admin, user_id, data, client_ip=client_ip, user_agent=user_agent,
        )

    return execute_action(
        request, event="user_updated", parse=parse, action=action,
        ok_path=path, ok_message="User updated.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )


@router.post("/users/{user_id}/enable", dependencies=[Depends(require_permission("users:enable"))])
def admin_user_enable(request: Request, ctx: AdminCtx, user_id: int, users: UserSvc,
                      background_tasks: BackgroundTasks):
    path = admin_url(request, "/users")

    def action(_data):
        client_ip, user_agent = _meta(request)
        user, raw_token = users.enable_user(
            ctx.admin, user_id, email_ready=_email_ready(request),
            client_ip=client_ip, user_agent=user_agent,
        )
        if raw_token is not None:
            background_tasks.add_task(
                deliver_account_email, request.app, user.username, raw_token, "activation",
                users.email_cooldown_key(user.id), request.app.state.account_email_cooldown,
            )

    return execute_action(
        request, event="user_enabled", action=action,
        ok_path=path, ok_message="User enabled.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )


@router.post("/users/{user_id}/disable", dependencies=[Depends(require_permission("users:disable"))])
def admin_user_disable(request: Request, ctx: AdminCtx, user_id: int, users: UserSvc):
    path = admin_url(request, "/users")

    def action(_data):
        client_ip, user_agent = _meta(request)
        users.disable_user(
            ctx.admin, user_id, client_ip=client_ip, user_agent=user_agent,
        )

    return execute_action(
        request, event="user_disabled", action=action,
        ok_path=path, ok_message="User disabled.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )


@router.post("/users/{user_id}/delete", dependencies=[Depends(require_permission("users:delete"))])
def admin_user_delete(request: Request, ctx: AdminCtx, user_id: int, users: UserSvc):
    path = admin_url(request, "/users")

    def action(_data):
        client_ip, user_agent = _meta(request)
        users.delete_user(
            ctx.admin, user_id, client_ip=client_ip, user_agent=user_agent,
        )

    return execute_action(
        request, event="user_deleted", action=action,
        ok_path=path, ok_message="User deleted.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )


@router.post("/users/{user_id}/reset-password", dependencies=[Depends(require_super_admin)])
def admin_user_reset_password(request: Request, ctx: AdminCtx, user_id: int, users: UserSvc,
                              background_tasks: BackgroundTasks):
    path = admin_url(request, "/users")

    def action(_data):
        client_ip, user_agent = _meta(request)
        user, raw_token = users.issue_reset(
            ctx.admin, user_id, email_ready=_email_ready(request),
            client_ip=client_ip, user_agent=user_agent,
        )
        purpose = purpose_for_password_state(user.password_initialized_at)
        background_tasks.add_task(
            deliver_account_email, request.app, user.username, raw_token, purpose,
            users.email_cooldown_key(user.id), request.app.state.account_email_cooldown,
        )

    return execute_action(
        request, action=action, event="user_password_reset_issued",
        ok_path=path, ok_message="Password email queued.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )
