"""Web-layer FastAPI dependencies, auth guards, and template rendering helpers."""

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

from fastapi import Depends, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ..backend.exceptions import AdminAuthError, CustomerAuthError
from ..backend.money import format_money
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
from .admin_session import AdminSession
from .customer_session import CustomerSession
from .customer_session_data import CustomerSessionData

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"


def admin_session(request: Request, session: Session) -> AdminUserOut | None:
    data = AdminSession.read(request)
    if data is None:
        return None
    return AdminAuthService(session).get_active_session(data.uid, data.session_version)


def is_admin(request: Request, session: Session) -> bool:
    return admin_session(request, session) is not None


@dataclass(frozen=True)
class AdminContext:
    session: Session
    admin: AdminUserOut
    settings: SettingsOut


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


def admin_base(request: Request) -> str:
    return request.app.state.admin_path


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


def _money(cents: int) -> str:
    return format_money(cents)


def _hhmm(ts: int) -> str:
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def templates_for() -> Jinja2Templates:
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["money"] = _money
    templates.env.filters["hhmm"] = _hhmm
    return templates


def _render(request: Request, session: Session, name: str, context: dict | None, *,
            status_code: int, admin_user: AdminUserOut | None, settings: SettingsOut | None) -> Response:
    settings = settings or SettingsService(session).get_settings()
    ctx: dict = {
        "admin_base": admin_base(request),
        "admin_logged_in": admin_user is not None,
        "admin_username": admin_user.username if admin_user is not None else None,
        "err": request.query_params.get("err"),
        "ok": request.query_params.get("ok"),
        "info": request.query_params.get("info"),
        "settings": settings,
        "currency_symbol": settings.currency_symbol,
        "image_url": request.app.state.image_store.url,
        "password_reset_enabled": getattr(request.app.state, "email_sender", None) is not None,
    }
    ctx.update(context or {})
    return request.app.state.templates.TemplateResponse(request, name, ctx, status_code=status_code)


def render(request: Request, session: Session, name: str, context: dict | None = None, *, status_code: int = 200):
    return _render(request, session, name, context, status_code=status_code, admin_user=None, settings=None)


def render_admin(request: Request, ctx: AdminContext, name: str, context: dict | None = None, *,
                 status_code: int = 200):
    return _render(
        request, ctx.session, name, context, status_code=status_code,
        admin_user=ctx.admin, settings=ctx.settings,
    )


def safe_filename_part(value: str, fallback: str = "table") -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "").strip("-.")
    return slug[:60] or fallback


def pdf_response(content: bytes, filename: str, *, inline: bool = False):
    from fastapi.responses import Response

    disposition = "inline" if inline else "attachment"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )


def order_receipt_pdf_response(receipt, settings, *, inline: bool = False):
    from ..backend.media import ReceiptPdfService

    return pdf_response(
        ReceiptPdfService.order_pdf(receipt, settings),
        f"receipt-order-{receipt.order_id}.pdf",
        inline=inline,
    )


def table_receipt_pdf_response(receipt, settings, *, inline: bool = False):
    from ..backend.media import ReceiptPdfService

    return pdf_response(
        ReceiptPdfService.table_pdf(receipt, settings),
        f"table-receipt-{safe_filename_part(receipt.table_name)}-sitting-{receipt.generation}.pdf",
        inline=inline,
    )
