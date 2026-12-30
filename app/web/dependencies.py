"""Web-layer FastAPI dependencies, auth guards, and URL/form helpers."""

from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from ..backend.exceptions import AdminAuthError, CustomerAuthError
from ..backend.schemas import AdminUserOut, SettingsOut, TableOut
from ..backend.services import (
    AdminAuthService,
    AdminBoardService,
    AnalyticsService,
    MenuService,
    NotificationService,
    OrderService,
    PasswordResetService,
    SettingsService,
    TableService,
)
from .admin_context import AdminContext
from .admin_session import AdminSession
from .customer_session import CustomerSession
from .customer_session_data import CustomerSessionData
from .rendering import admin_base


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
    return AdminContext(session=session, admin=admin, settings=SettingsService(session).get_settings())


AdminCtx = Annotated[AdminContext, Depends(get_admin_context)]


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


def get_analytics_service(session: DbSession) -> AnalyticsService:
    return AnalyticsService(session)


def get_password_reset_service(session: DbSession) -> PasswordResetService:
    return PasswordResetService(session)


def get_notification_service(session: DbSession) -> NotificationService:
    return NotificationService(session)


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
PasswordResetSvc = Annotated[PasswordResetService, Depends(get_password_reset_service)]


def customer_session(request: Request) -> CustomerSessionData | None:
    return CustomerSession.read(request)


def require_customer(request: Request, tables: TableService) -> tuple[CustomerSessionData, TableOut]:
    sess = customer_session(request)
    if sess is None:
        raise CustomerAuthError("login")
    table = tables.get_current(sess.table_id, sess.generation)
    if table is None:
        raise CustomerAuthError("ended")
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
