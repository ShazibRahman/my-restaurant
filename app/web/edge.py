"""HTTP edge policy: body limits, rate limits, CSRF, security headers, error pages."""

import logging
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from ..backend.config import MAX_REQUEST_BODY_BYTES
from ..backend.exceptions import (
    AdminAuthError,
    ConflictError,
    CustomerAuthError,
    DomainValidationError,
    ForbiddenError,
    NotFoundError,
    RateLimitUnavailableError,
)
from ..backend.security import RequestBodyLimitMiddleware
from .log_paths import safe_log_path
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

    def _rate_limit_plain_response(retry_after, *, cache_control):
        return _security_headers(PlainTextResponse(
            "Too many requests — please wait a moment and try again.",
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        ), cache_control=cache_control)

    def _unavailable_plain_response(*, cache_control):
        return _security_headers(PlainTextResponse(
            "Service temporarily unavailable — please try again shortly.",
            status_code=503,
        ), cache_control=cache_control)

    @app.middleware("http")
    async def limit_and_headers(request: Request, call_next):
        path = request.url.path
        log_path = safe_log_path(request)
        exempt = path.startswith(("/static/", "/uploads/"))
        cache_control = None if exempt else "no-store"
        content_length = request.headers.get("content-length")
        if content_length is not None:
            too_large = (
                content_length.isascii() and content_length.isdigit()
                and int(content_length) > MAX_REQUEST_BODY_BYTES
            )
            if too_large:
                logger.warning(
                    "%s - request_too_large method=%s path=%r content_length=%s",
                    request.client.host if request.client else "unknown",
                    request.method, log_path, content_length,
                )
                return _security_headers(
                    PlainTextResponse("Request body too large.", status_code=413),
                    cache_control=cache_control,
                )
        client_ip = request.client.host if request.client else "unknown"
        bot_blocker = getattr(request.app.state, "bot_blocker", None)
        try:
            if bot_blocker is not None and not exempt:
                blocked_for = await run_in_threadpool(bot_blocker.blocked_for, client_ip)
                if blocked_for:
                    return _rate_limit_plain_response(blocked_for, cache_control=cache_control)
            if not exempt:
                retry_after = await run_in_threadpool(
                    request.app.state.request_limiter.check,
                    client_ip,
                    is_write=request.method not in ("GET", "HEAD", "OPTIONS"),
                )
                if retry_after:
                    logger.debug(
                        "%s - rate_limited method=%s path=%r retry_after=%s",
                        client_ip, request.method, log_path, retry_after,
                    )
                    return _rate_limit_plain_response(retry_after, cache_control=cache_control)
        except RateLimitUnavailableError:
            logger.error(
                "%s - rate_limit_unavailable surface=edge method=%s path=%r",
                client_ip, request.method, log_path,
            )
            return _unavailable_plain_response(cache_control=cache_control)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin") or request.headers.get("referer")
            if not origin:
                logger.warning(
                    "%s - csrf_blocked method=%s path=%r origin=missing",
                    client_ip, request.method, log_path,
                )
                return _security_headers(
                    PlainTextResponse("Cross-site request blocked.", status_code=403),
                    cache_control=cache_control,
                )
            parsed = urlsplit(origin)
            origin_netloc = parsed.netloc.lower()
            trusted = {(request.url.scheme.lower(), request.url.netloc.lower())}
            base = getattr(request.app.state, "public_base_url", "")
            if base:
                parsed_base = urlsplit(base)
                if parsed_base.netloc:
                    trusted.add((parsed_base.scheme.lower(), parsed_base.netloc.lower()))
            if (parsed.scheme.lower(), origin_netloc) not in trusted:
                logger.warning(
                    "%s - csrf_blocked method=%s path=%r origin=%r",
                    client_ip, request.method, log_path, origin_netloc,
                )
                return _security_headers(
                    PlainTextResponse("Cross-site request blocked.", status_code=403),
                    cache_control=cache_control,
                )
        response = await call_next(request)
        if response.status_code == 404 and bot_blocker is not None and not exempt:
            try:
                retry_after = await run_in_threadpool(bot_blocker.record_404, client_ip, log_path)
            except RateLimitUnavailableError:
                logger.error(
                    "%s - rate_limit_unavailable surface=edge method=%s path=%r",
                    client_ip, request.method, log_path,
                )
                return _unavailable_plain_response(cache_control=cache_control)
            if retry_after:
                logger.warning(
                    "%s - bot_blocked surface=edge method=%s path=%r retry_after=%s "
                    "threshold=%s window_seconds=%s ban_seconds=%s",
                    client_ip, request.method, log_path, retry_after,
                    bot_blocker.threshold, bot_blocker.window_seconds, bot_blocker.ban_seconds,
                )
                return _rate_limit_plain_response(retry_after, cache_control=cache_control)
        if path.startswith("/static/") and path.endswith((".js", ".css")):
            response.headers["Cache-Control"] = "no-cache"
        return _security_headers(response, cache_control=cache_control)

    def _error_page(request: Request, status_code: int, message: str):
        admin_path = getattr(request.app.state, "admin_path", "")
        path = request.url.path
        in_admin = bool(admin_path) and (path == admin_path or path.startswith(admin_path + "/"))
        is_admin_root = path.rstrip("/") == admin_path.rstrip("/")
        return render(request, "error.html", {
            "message": message,
            "error_home_url": (admin_path + "/login") if in_admin and is_admin_root else (admin_path if in_admin else "/"),
            "error_home_label": "Back to admin" if in_admin else "Back to start",
        }, status_code=status_code)

    @app.exception_handler(RateLimitUnavailableError)
    async def rate_limit_unavailable_handler(request: Request, exc: RateLimitUnavailableError):
        logger.error(
            "%s - rate_limit_unavailable method=%s path=%r",
            request.client.host if request.client else "unknown",
            request.method, safe_log_path(request),
        )
        return _error_page(request, 503, "Service temporarily unavailable. Please try again shortly.")

    @app.exception_handler(CustomerAuthError)
    async def customer_auth_handler(request: Request, exc: CustomerAuthError):
        logger.info(
            "%s - customer_auth_denied reason=%s method=%s path=%r",
            request.client.host if request.client else "unknown",
            exc.reason, request.method, safe_log_path(request),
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
            request.method, safe_log_path(request),
        )
        if request.method in ("GET", "HEAD"):
            return RedirectResponse(request.app.state.admin_path + "/login", status_code=303)
        return PlainTextResponse("Admin authentication required", status_code=401)

    @app.exception_handler(NotFoundError)
    async def not_found_handler(request: Request, exc: NotFoundError):
        logger.info(
            "%s - not_found method=%s path=%r detail=%s",
            request.client.host if request.client else "unknown",
            request.method, safe_log_path(request), str(exc) or "Not found.",
        )
        return _error_page(request, 404, str(exc) or "Not found.")

    @app.exception_handler(ForbiddenError)
    async def forbidden_handler(request: Request, exc: ForbiddenError):
        admin = getattr(request.state, "admin_user", None)
        user = getattr(admin, "username", None) or "unknown"
        logger.warning(
            "%s - forbidden method=%s path=%r detail=%s user=%r",
            request.client.host if request.client else "unknown",
            request.method, safe_log_path(request), str(exc) or "Not allowed.", user,
        )
        return _error_page(request, 403, str(exc) or "Not allowed.")

    @app.exception_handler(ConflictError)
    async def conflict_handler(request: Request, exc: ConflictError):
        logger.info(
            "%s - conflict method=%s path=%r detail=%s",
            request.client.host if request.client else "unknown",
            request.method, safe_log_path(request),
            str(exc) or "That is not possible right now.",
        )
        return _error_page(request, 409, str(exc) or "That is not possible right now.")

    @app.exception_handler(DomainValidationError)
    async def validation_handler(request: Request, exc: DomainValidationError):
        logger.info(
            "%s - validation_failed method=%s path=%r detail=%s",
            request.client.host if request.client else "unknown",
            request.method, safe_log_path(request), str(exc) or "Invalid input.",
        )
        return _error_page(request, 400, str(exc) or "Invalid input.")

    @app.exception_handler(RequestValidationError)
    async def request_validation_handler(request: Request, exc: RequestValidationError):
        logger.info(
            "%s - request_invalid method=%s path=%r",
            request.client.host if request.client else "unknown",
            request.method, safe_log_path(request),
        )
        return _error_page(request, 422, "Invalid request. Check the details and try again.")

    @app.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request: Request, exc: StarletteHTTPException):
        if exc.status_code >= 400 and exc.status_code != 404:
            logger.warning(
                "%s - http_error status=%s method=%s path=%r",
                request.client.host if request.client else "unknown",
                exc.status_code, request.method, safe_log_path(request),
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
