"""Typed customer session cookie adapter."""

from fastapi import Request, Response

from ..backend.security import CookieService
from .cookie_attrs import cookie_attrs
from .customer_session_data import CustomerSessionData


class CustomerSession:
    COOKIE_NAME = CookieService.CUST_COOKIE_NAME
    MAX_AGE = 7 * 24 * 3600

    @staticmethod
    def _valid_hex32(value) -> bool:
        return isinstance(value, str) and len(value) == 32 and all(c in "0123456789abcdef" for c in value)

    @classmethod
    def read(cls, request: Request) -> CustomerSessionData | None:
        payload = CookieService.read_cookie(
            request.cookies.get(cls.COOKIE_NAME), request.app.state.secret_key, "cust"
        )
        if (
            payload is None
            or not cls._valid_hex32(payload.get("sid"))
            or type(payload.get("tid")) is not int
            or type(payload.get("gen")) is not int
            or not isinstance(payload.get("qr"), str) or not payload["qr"]
        ):
            return None
        return CustomerSessionData(payload["sid"], payload["tid"], payload["gen"], payload["qr"])

    @classmethod
    def issue(cls, request: Request, response: Response, sid: str, table_id: int,
              generation: int, qr_token: str) -> None:
        value = CookieService.make_cookie(
            {"sid": sid, "tid": table_id, "gen": generation, "qr": qr_token},
            request.app.state.secret_key, "cust", cls.MAX_AGE,
        )
        response.set_cookie(cls.COOKIE_NAME, value, max_age=cls.MAX_AGE, **cookie_attrs(request))
