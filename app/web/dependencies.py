"""Web-layer FastAPI dependencies, auth guards, and URL/form helpers."""

import logging
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from ..backend.exceptions import AdminAuthError, CustomerAuthError, ForbiddenError
from ..backend.schemas import AdminUserOut, SettingsOut, TableOut
from ..backend.services import (
    AccountTokenService,
    AdminAuthService,
    AdminBoardService,
    AnalyticsService,
    AuthorizationService,
    MenuService,
    NotificationService,
    OrderService,
    RoleManagementService,
    SettingsService,
    TableService,
    UserManagementService,
)
from .admin_context import AdminContext
from .admin_session import AdminSession
from .customer_session import CustomerSession
from .customer_session_data import CustomerSessionData
from .log_paths import safe_log_path
from .rendering import admin_base, render

logger = logging.getLogger("restaurant")


def admin_session(request: Request, session: Session) -> AdminUserOut | None:
    data = AdminSession.read(request)
    if data is None:
        return None
    return AdminAuthService(session).get_active_session(data.uid, data.session_version)


def is_admin(request: Request, session: Session) -> bool:
    return admin_session(request, session) is not None


def get_db(request: Request):
    session = request.app.state.database.new_session()
    try:
        yield session
    finally:
        session.close()


DbSession = Annotated[Session, Depends(get_db)]


def get_admin_context(request: Request, session: DbSession) -> AdminContext:
    admin = admin_session(request, session)
    if admin is None:
        raise AdminAuthError()
    request.state.admin_user = admin
    config = request.app.state.rate_limit_config
    policy = config.super_admin_requests if admin.is_super_admin else config.staff_requests
    retry_after = request.app.state.rate_limiter.check((policy, f"user:{admin.id}"))
    if retry_after:
        client_ip = request.client.host if request.client else "unknown"
        logger.warning(
            "%s - rate_limited policy=%s user_id=%s method=%s path=%r retry_after=%s",
            client_ip, policy.name, admin.id, request.method, safe_log_path(request), retry_after,
        )
        raise HTTPException(
            status_code=429,
            detail="Too many requests — please wait a moment and try again.",
            headers={"Retry-After": str(retry_after)},
        )
    settings = SettingsService(session).get_settings()
    with session.begin():
        authz = AuthorizationService(session)
        permissions = authz.permissions_for(admin)
        landing_path = authz.landing_path(admin, permissions)
    return AdminContext(
        session=session, admin=admin, settings=settings,
        permissions=permissions, landing_path=landing_path,
    )


AdminCtx = Annotated[AdminContext, Depends(get_admin_context)]


def get_authorization_service(session: DbSession) -> AuthorizationService:
    return AuthorizationService(session)


AuthzSvc = Annotated[AuthorizationService, Depends(get_authorization_service)]


def require_permission(permission: str):
    def dependency(ctx: AdminCtx) -> None:
        if not ctx.can(permission):
            raise ForbiddenError("You do not have permission to perform this action.")
    return dependency


def require_super_admin(request: Request, ctx: AdminCtx) -> None:
    if not ctx.admin.is_super_admin:
        raise ForbiddenError("Super Admin access is required.")


def get_menu_service(request: Request, session: DbSession) -> MenuService:
    return MenuService(session, request.app.state.image_store)


def get_table_service(session: DbSession) -> TableService:
    return TableService(session)


def get_order_service(session: DbSession) -> OrderService:
    return OrderService(session)


def get_settings_service(session: DbSession) -> SettingsService:
    return SettingsService(session)


def get_admin_auth_service(session: DbSession) -> AdminAuthService:
    return AdminAuthService(session)


def get_analytics_service(request: Request, session: DbSession) -> AnalyticsService:
    return AnalyticsService(session, timezone=request.app.state.restaurant_timezone)


def get_account_token_service(request: Request, session: DbSession) -> AccountTokenService:
    return AccountTokenService(session, config=request.app.state.account_token_config)


def get_notification_service(session: DbSession) -> NotificationService:
    return NotificationService(session)


def get_role_management_service(session: DbSession) -> RoleManagementService:
    return RoleManagementService(session)


def get_user_management_service(request: Request, session: DbSession) -> UserManagementService:
    tokens = AccountTokenService(session, config=request.app.state.account_token_config)
    return UserManagementService(session, tokens, request.app.state.account_email_cooldown)


def get_admin_board_service(session: DbSession) -> AdminBoardService:
    return AdminBoardService(session)


MenuSvc = Annotated[MenuService, Depends(get_menu_service)]
TableSvc = Annotated[TableService, Depends(get_table_service)]
OrderSvc = Annotated[OrderService, Depends(get_order_service)]
NotificationSvc = Annotated[NotificationService, Depends(get_notification_service)]
AdminBoardSvc = Annotated[AdminBoardService, Depends(get_admin_board_service)]
SettingsSvc = Annotated[SettingsService, Depends(get_settings_service)]
AdminAuthSvc = Annotated[AdminAuthService, Depends(get_admin_auth_service)]
AnalyticsSvc = Annotated[AnalyticsService, Depends(get_analytics_service)]
AccountTokenSvc = Annotated[AccountTokenService, Depends(get_account_token_service)]
RoleSvc = Annotated[RoleManagementService, Depends(get_role_management_service)]
UserSvc = Annotated[UserManagementService, Depends(get_user_management_service)]


def customer_session(request: Request) -> CustomerSessionData | None:
    return CustomerSession.read(request)


def rate_limit_response(request: Request, retry_after: int, *, policy: str) -> Response:
    client_ip = request.client.host if request.client else "unknown"
    logger.warning(
        "%s - rate_limited policy=%s method=%s path=%r retry_after=%s",
        client_ip, policy, request.method, safe_log_path(request), retry_after,
    )
    response = render(request, "error.html", {
        "message": "Too many requests — please wait a moment and try again.",
    }, status_code=429)
    response.headers["Retry-After"] = str(retry_after)
    return response


def require_customer(request: Request, tables: TableService) -> tuple[CustomerSessionData, TableOut]:
    sess = customer_session(request)
    if sess is None:
        raise CustomerAuthError("login")
    table = tables.get_current(sess.table_id, sess.generation)
    if table is None:
        raise CustomerAuthError("ended")
    if table.qr_token != sess.qr_token:
        raise CustomerAuthError("rotated")
    return sess, table


async def form_dict(request: Request) -> dict:
    return dict(await request.form())


def admin_url(request: Request, path: str = "") -> str:
    return admin_base(request).rstrip("/") + path


def safe_return_to(request: Request, value) -> str:
    base = admin_base(request).rstrip("/")
    return base + "/orders" if value in (base + "/orders", "/admin/orders") else base + "/tables"


def redirect_to(path: str, *, err: str | None = None, ok: str | None = None, **extra) -> RedirectResponse:
    params = {k: v for k, v in {"err": err, "ok": ok, **extra}.items() if v is not None}
    url = f"{path}?{urlencode(params)}" if params else path
    return RedirectResponse(url, status_code=303)


def first_validation_message(exc) -> str:
    try:
        return str(exc.errors()[0]["msg"]).removeprefix("Value error, ")
    except Exception:
        return "Invalid input."


def parse_version(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1
