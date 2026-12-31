"""HTTP edge policy: body limits, rate limits, CSRF, security headers, error pages."""

import logging
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, RedirectResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..backend.config import MAX_REQUEST_BODY_BYTES
from ..backend.exceptions import (
    AdminAuthError,
    ConflictError,
    CustomerAuthError,
    DomainValidationError,
    ForbiddenError,
    NotFoundError,
)
from ..backend.security import RequestBodyLimitMiddleware
from .rendering import render

logger = logging.getLogger("restaurant")


def install_edge_policy(app: FastAPI, *, s3_origins: list[str]) -> None:
    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES)

    img_src = " ".join(["'self'", "data:", *s3_origins])

    def _security_headers(response, *, cache_control=None):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        response.headers.setdefault(
            "Content-Security-Policy",
            f"default-src 'self'; img-src {img_src}; style-src 'self' 'unsafe-inline'; "
            f"script-src 'self'; connect-src 'self'; form-action 'self'; "
            "frame-ancestors 'none'; base-uri 'self'",
        )
        if cache_control:
            response.headers.setdefault("Cache-Control", cache_control)
        return response

    @app.middleware("http")
    async def limit_and_headers(request: Request, call_next):
        path = request.url.path
        exempt = path.startswith(("/static/", "/uploads/"))
        cache_control = None if exempt else "no-store"
        content_length = request.headers.get("content-length")
        if content_length is not None:
            too_large = content_length.isdigit() and int(content_length) > MAX_REQUEST_BODY_BYTES
            if too_large:
                logger.warning(
                    "%s - request_too_large method=%s path=%r content_length=%s",
                    request.client.host if request.client else "unknown",
                    request.method, path, content_length,
                )
                return _security_headers(
                    PlainTextResponse("Request body too large.", status_code=413),
                    cache_control=cache_control,
                )
        client_ip = request.client.host if request.client else "unknown"
        bot_blocker = getattr(request.app.state, "bot_blocker", None)
        if bot_blocker is not None and not exempt:
            blocked_for = bot_blocker.blocked_for(client_ip)
            if blocked_for:
                logger.warning(
                    "%s - bot_blocked method=%s path=%r retry_after=%s",
                    client_ip, request.method, path, blocked_for,
                )
                return _security_headers(PlainTextResponse(
                    "Too many requests — please wait a moment and try again.",
                    status_code=429,
                    headers={"Retry-After": str(blocked_for)},
                ), cache_control=cache_control)
        if not exempt:
            retry_after = request.app.state.request_limiter.check(
                client_ip, is_write=request.method not in ("GET", "HEAD", "OPTIONS")
            )
            if retry_after:
                logger.warning(
                    "%s - rate_limited method=%s path=%r retry_after=%s",
                    client_ip, request.method, path, retry_after,
                )
                return _security_headers(PlainTextResponse(
                    "Too many requests — please wait a moment and try again.",
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                ), cache_control=cache_control)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin") or request.headers.get("referer")
            if origin:
                origin_netloc = urlsplit(origin).netloc.lower()
                trusted = {request.url.netloc.lower()}
                base = getattr(request.app.state, "public_base_url", "")
                if base:
                    base_netloc = urlsplit(base).netloc.lower()
                    if base_netloc:
                        trusted.add(base_netloc)
                if origin_netloc not in trusted:
                    logger.warning(
                        "%s - csrf_blocked method=%s path=%r origin=%r",
                        client_ip, request.method, path, origin_netloc,
                    )
                    return _security_headers(
                        PlainTextResponse("Cross-site request blocked.", status_code=403),
                        cache_control=cache_control,
                    )
        response = await call_next(request)
        if response.status_code == 404 and bot_blocker is not None and not exempt:
            retry_after = bot_blocker.record_404(client_ip, path)
            if retry_after:
                logger.warning(
                    "%s - bot_blocked method=%s path=%r retry_after=%s",
                    client_ip, request.method, path, retry_after,
                )
                return _security_headers(PlainTextResponse(
                    "Too many requests — please wait a moment and try again.",
                    status_code=429,
                    headers={"Retry-After": str(retry_after)},
                ), cache_control=cache_control)
        if path.startswith("/static/") and path.endswith((".js", ".css")):
            response.headers["Cache-Control"] = "no-cache"
        return _security_headers(response, cache_control=cache_control)

    def _error_page(request: Request, status_code: int, message: str):
        return render(request, "error.html", {"message": message}, status_code=status_code)

    @app.exception_handler(CustomerAuthError)
    async def customer_auth_handler(request: Request, exc: CustomerAuthError):
        logger.info(
            "%s - customer_auth_denied reason=%s method=%s path=%r",
            request.client.host if request.client else "unknown",
            exc.reason, request.method, request.url.path,
        )
        if exc.reason == "login" and request.method in ("GET", "HEAD"):
            return RedirectResponse("/", status_code=303)
        if exc.reason == "ended":
            message = "This table's sitting has ended — please scan the QR code on the table."
        elif exc.reason == "rotated":
            message = "This table's QR code changed — please scan the current QR code on the table."
        else:
            message = "Please scan the QR code on your table to continue."
        return _error_page(request, 403, message)

    @app.exception_handler(AdminAuthError)
    async def admin_auth_handler(request: Request, exc: AdminAuthError):
        logger.warning(
            "%s - admin_auth_required method=%s path=%r",
            request.client.host if request.client else "unknown",
            request.method, request.url.path,
        )
        if request.method in ("GET", "HEAD"):
            return RedirectResponse(request.app.state.admin_path + "/login", status_code=303)
        return PlainTextResponse("Admin authentication required", status_code=401)

    @app.exception_handler(NotFoundError)
    async def not_found_handler(request: Request, exc: NotFoundError):
        logger.info(
            "%s - not_found method=%s path=%r detail=%s",
            request.client.host if request.client else "unknown",
            request.method, request.url.path, str(exc) or "Not found.",
        )
        return _error_page(request, 404, str(exc) or "Not found.")

    @app.exception_handler(ForbiddenError)
    async def forbidden_handler(request: Request, exc: ForbiddenError):
        logger.warning(
            "%s - forbidden method=%s path=%r detail=%s",
            request.client.host if request.client else "unknown",
            request.method, request.url.path, str(exc) or "Not allowed.",
        )
        return _error_page(request, 403, str(exc) or "Not allowed.")

    @app.exception_handler(ConflictError)
    async def conflict_handler(request: Request, exc: ConflictError):
        logger.info(
            "%s - conflict method=%s path=%r detail=%s",
            request.client.host if request.client else "unknown",
            request.method, request.url.path,
            str(exc) or "That is not possible right now.",
        )
        return _error_page(request, 409, str(exc) or "That is not possible right now.")

    @app.exception_handler(DomainValidationError)
    async def validation_handler(request: Request, exc: DomainValidationError):
        logger.info(
            "%s - validation_failed method=%s path=%r detail=%s",
            request.client.host if request.client else "unknown",
            request.method, request.url.path, str(exc) or "Invalid input.",
        )
        return _error_page(request, 400, str(exc) or "Invalid input.")

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(request: Request, exc: RequestValidationError):
        logger.info(
            "%s - request_invalid method=%s path=%r",
            request.client.host if request.client else "unknown",
            request.method, request.url.path,
        )
        return _error_page(request, 422, "Invalid request. Check the details and try again.")

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        if exc.status_code >= 400:
            log = logger.info if exc.status_code == 404 else logger.warning
            log(
                "%s - http_error status=%s method=%s path=%r",
                request.client.host if request.client else "unknown",
                exc.status_code, request.method, request.url.path,
            )
        if exc.status_code in (403, 404) and request.method in ("GET", "HEAD"):
            return _error_page(request, exc.status_code, str(exc.detail))
        headers = exc.headers if isinstance(exc, StarletteHTTPException) else None
        return PlainTextResponse(str(exc.detail), status_code=exc.status_code, headers=headers)

    @app.get("/favicon.ico", include_in_schema=False)
    async def favicon():
        return RedirectResponse("/static/favicon.svg", status_code=307)

    @app.get("/robots.txt", include_in_schema=False)
    async def robots_txt():
        return PlainTextResponse("User-agent: *\nDisallow: /t/\n")

    @app.get("/sitemap.xml", include_in_schema=False)
    async def sitemap_xml(request: Request):
        base = app.state.public_base_url or str(request.base_url).rstrip("/")
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
            f"<url><loc>{escape(base + '/')}</loc></url></urlset>"
        )
        return PlainTextResponse(xml, media_type="application/xml")
