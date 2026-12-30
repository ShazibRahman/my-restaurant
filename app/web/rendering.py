"""Template rendering with explicit settings and page context."""

from datetime import datetime
from pathlib import Path

from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import Response
from fastapi.templating import Jinja2Templates

from ..backend.money import format_money
from ..backend.schemas import AdminUserOut, SettingsOut
from .admin_context import AdminContext

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"
DEFAULT_SETTINGS = SettingsOut(currency_code="INR", currency_symbol="₹")


def admin_base(request: Request) -> str:
    return request.app.state.admin_path


def _money(cents: int) -> str:
    return format_money(cents)


def _hhmm(ts: int, timezone: ZoneInfo) -> str:
    return datetime.fromtimestamp(ts, timezone).strftime("%H:%M")


def _status_label(value: str) -> str:
    return {
        "super_admin": "Super Admin",
        "setup_pending": "Setup pending",
        "disabled": "Disabled",
        "active": "Active",
        "deleted": "Deleted",
    }.get(value, value)


def templates_for(timezone: ZoneInfo | None = None) -> Jinja2Templates:
    from ..backend.config.timezone import DEFAULT_RESTAURANT_TIMEZONE

    tz = timezone or ZoneInfo(DEFAULT_RESTAURANT_TIMEZONE)
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["money"] = _money
    templates.env.filters["hhmm"] = lambda ts: _hhmm(ts, tz)
    templates.env.filters["status_label"] = _status_label
    return templates


def _render(request: Request, name: str, context: dict | None, *,
            status_code: int, admin_user: AdminUserOut | None,
            settings: SettingsOut | None, admin_context: AdminContext | None = None) -> Response:
    settings = settings or DEFAULT_SETTINGS
    base = admin_base(request)
    can = admin_context.can if admin_context is not None else (lambda _permission: False)
    landing_path = admin_context.landing_path if admin_context is not None else None
    ctx: dict = {
        "admin_base": base,
        "admin_home": (base + landing_path) if landing_path else base,
        "admin_logged_in": admin_user is not None,
        "admin_username": admin_user.username if admin_user is not None else None,
        "admin_name": admin_user.name if admin_user is not None else None,
        "is_super_admin": bool(admin_user and admin_user.is_super_admin),
        "permissions": admin_context.permissions if admin_context is not None else frozenset(),
        "can": can,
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


def render(request: Request, name: str, context: dict | None = None, *,
           settings: SettingsOut | None = None, status_code: int = 200) -> Response:
    return _render(
        request, name, context, status_code=status_code,
        admin_user=None, settings=settings,
    )


def render_admin(request: Request, ctx: AdminContext, name: str, context: dict | None = None, *,
                 status_code: int = 200) -> Response:
    return _render(
        request, name, context, status_code=status_code,
        admin_user=ctx.admin, settings=ctx.settings, admin_context=ctx,
    )
