import logging

from fastapi import APIRouter, Depends, Form, Request

from ...backend.schemas import RoleIn
from ..dependencies import (
    admin_url,
    AdminCtx,
    require_super_admin,
    RoleSvc,
)
from ..form_action import execute_action
from ..rendering import render_admin
from ...backend.security.permissions import permission_catalog

router = APIRouter()
logger = logging.getLogger("restaurant.roles")


@router.get("/roles/permissions", dependencies=[Depends(require_super_admin)])
def admin_role_permissions():
    return {"modules": permission_catalog()}


@router.get("/roles", dependencies=[Depends(require_super_admin)])
def admin_roles(request: Request, ctx: AdminCtx, roles: RoleSvc):
    return render_admin(request, ctx, "admin_roles.html", {
        "roles": roles.list_roles(ctx.admin),
    })


@router.post("/roles", dependencies=[Depends(require_super_admin)])
def admin_role_create(request: Request, ctx: AdminCtx, roles: RoleSvc,
                      name: str = Form(""), description: str = Form(""),
                      permissions: list[str] = Form([])):
    path = admin_url(request, "/roles")

    def parse():
        return RoleIn(name=name, description=description, permissions=permissions)

    def action(data):
        client_ip = request.client.host if request.client else None
        roles.create_role(
            ctx.admin, data, client_ip=client_ip,
            user_agent=request.headers.get("user-agent"),
        )

    return execute_action(
        request, event="role_created", parse=parse, action=action,
        ok_path=path, ok_message="Role created.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )


@router.post("/roles/{role_id}/update", dependencies=[Depends(require_super_admin)])
def admin_role_update(request: Request, ctx: AdminCtx, role_id: int, roles: RoleSvc,
                      name: str = Form(""), description: str = Form(""),
                      permissions: list[str] = Form([])):
    path = admin_url(request, "/roles")

    def parse():
        return RoleIn(name=name, description=description, permissions=permissions)

    def action(data):
        client_ip = request.client.host if request.client else None
        roles.update_role(
            ctx.admin, role_id, data, client_ip=client_ip,
            user_agent=request.headers.get("user-agent"),
        )

    return execute_action(
        request, event="role_updated", parse=parse, action=action,
        ok_path=path, ok_message="Role updated.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )


@router.post("/roles/{role_id}/delete", dependencies=[Depends(require_super_admin)])
def admin_role_delete(request: Request, ctx: AdminCtx, role_id: int, roles: RoleSvc):
    path = admin_url(request, "/roles")

    def action(_data):
        client_ip = request.client.host if request.client else None
        roles.delete_role(
            ctx.admin, role_id, client_ip=client_ip,
            user_agent=request.headers.get("user-agent"),
        )

    return execute_action(
        request, action=action, event="role_deleted",
        ok_path=path, ok_message="Role deleted.", error_path=path,
        actor=ctx.admin.username, log=logger,
    )
