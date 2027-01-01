"""Typed admin session cookie adapter."""

from fastapi import Request, Response

from ..backend.schemas import AdminUserOut
from ..backend.security import CookieService
from .admin_session_data import AdminSessionData
from .cookie_attrs import cookie_attrs


class AdminSession:
    COOKIE_NAME = CookieService.ADMIN_COOKIE_NAME
    MAX_AGE = 12 * 3600

    @classmethod
    def read(cls, request: Request) -> AdminSessionData | None:
        payload = CookieService.read_cookie(
            request.cookies.get(cls.COOKIE_NAME), request.app.state.secret_key, "adm"
        )
        if payload is None:
            return None
        return AdminSessionData(payload.get("uid"), payload.get("sv"))

    @classmethod
    def issue(cls, request: Request, response: Response, user: AdminUserOut) -> None:
        value = CookieService.make_cookie(
            {"uid": user.id, "sv": user.session_version},
            request.app.state.secret_key, "adm", cls.MAX_AGE,
        )
        response.set_cookie(cls.COOKIE_NAME, value, max_age=cls.MAX_AGE, **cookie_attrs(request))

    @classmethod
    def clear(cls, request: Request, response: Response) -> None:
        response.delete_cookie(cls.COOKIE_NAME, **cookie_attrs(request))
