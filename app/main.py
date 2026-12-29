"""Composition root: wires backend database/services into the FastAPI web layer."""

import logging
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit
from xml.sax.saxutils import escape

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from .backend.database import Database
from .backend.exceptions import (
    AdminAuthError,
    ConflictError,
    CustomerAuthError,
    DomainValidationError,
    ForbiddenError,
    NotFoundError,
)
from .backend.emailing import build_email_sender_from_env
from .backend.media import ImageStore, S3ImageService
from .backend.security import (
    InMemoryResetCooldown,
    LoginThrottle,
    RequestBodyLimitMiddleware,
    RequestLimiter,
)
from .backend.services import AdminAuthService, NotificationService
from .backend.services.admin_path_policy import AdminPathPolicy, router_prefixes
from .web.dependencies import STATIC_DIR, render, templates_for
from .web.routes import (
    admin_analytics_routes,
    admin_auth_routes,
    admin_menu_routes,
    admin_order_routes,
    admin_password_reset_routes,
    admin_settings_routes,
    admin_table_routes,
    customer_routes,
)

logger = logging.getLogger("restaurant")


def _load_or_create_secret(db_path: str) -> bytes:
    key_path = Path(db_path).resolve().parent / "secret.key"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(100):
        if key_path.exists():
            try:
                data = key_path.read_bytes()
            except OSError:
                data = b""
            if len(data) >= 32:
                return data
            time.sleep(0.02)
            continue
        try:
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            time.sleep(0.02)
            continue
        token = secrets.token_hex(32).encode()
        try:
            os.write(fd, token)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
        return token
    data = key_path.read_bytes()
    if len(data) < 32:
        raise RuntimeError("Could not initialize secret.key safely.")
    return data


_UNSET = object()
_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


MAX_REQUEST_BODY_BYTES = 8 * 1024 * 1024


def load_env_file(path: str | Path | None = None) -> None:
    load_dotenv(dotenv_path=path or _ENV_FILE, override=False)


def _required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def _valid_public_base_url(value: str) -> bool:
    if not value or any(char.isspace() for char in value):
        return False
    if any(char in '<>"\'' for char in value):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.query or parsed.fragment:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:[]")
    if any(char not in allowed for char in parsed.netloc) or parsed.netloc.endswith(":"):
        return False
    return True


def _build_s3_image_service():
    endpoint = os.environ.get("S3_BASE_URL", "").strip()
    bucket = os.environ.get("S3_BUCKET", "").strip()
    access_key = os.environ.get("S3_ACCESS_KEY", "").strip()
    secret_key = os.environ.get("S3_SECRET_KEY", "").strip()
    if not any((endpoint, bucket, access_key, secret_key)):
        return None
    if not all((endpoint, bucket, access_key, secret_key)):
        raise RuntimeError(
            "S3 storage configuration is incomplete: set S3_BASE_URL, S3_BUCKET, "
            "S3_ACCESS_KEY, and S3_SECRET_KEY."
        )
    return S3ImageService(
        endpoint_url=endpoint,
        bucket=bucket,
        access_key=access_key,
        secret_key=secret_key,
        region=os.environ.get("S3_REGION", "us-east-1").strip() or "us-east-1",
        public_base_url=os.environ.get("S3_PUBLIC_BASE_URL", "").strip() or None,
        prefix=os.environ.get("S3_PREFIX", "").strip(),
    )


def create_app(
    *,
    db_path: str | Path | None = None,
    upload_dir: str | Path | None = None,
    secret_key: bytes | None = None,
    admin_password: str | None = None,
    admin_username: str | None = None,
    admin_path: str | None = None,
    public_base_url: str | None = None,
    s3_image_service=_UNSET,
    email_sender=_UNSET,
    reset_cooldown=_UNSET,
) -> FastAPI:
    resolved_db = str(db_path if db_path is not None else _required_env("DB_PATH"))
    resolved_uploads = Path(upload_dir if upload_dir is not None else _required_env("UPLOAD_DIR"))
    resolved_uploads.mkdir(parents=True, exist_ok=True)

    if secret_key is not None:
        key = secret_key
    else:
        env_secret = os.environ.get("SECRET_KEY", "").strip()
        key = env_secret.encode("utf-8") if env_secret else _load_or_create_secret(resolved_db)
    if len(key) < 32:
        raise RuntimeError("SECRET_KEY must be at least 32 bytes.")

    app = FastAPI(title="My Restaurant", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.upload_dir = resolved_uploads
    s3_service = _build_s3_image_service() if s3_image_service is _UNSET else s3_image_service
    app.state.image_store = ImageStore(resolved_uploads, s3_service)
    s3_origins = app.state.image_store.origins()
    app.state.secret_key = key
    resolved_admin_username = (
        admin_username if admin_username is not None else os.environ.get("ADMIN_USERNAME")
    )
    resolved_admin_password = admin_password if admin_password is not None else os.environ.get("ADMIN_PASSWORD")
    app.state.login_throttle = LoginThrottle()
    app.state.request_limiter = RequestLimiter()
    app.state.password_reset_limiter = RequestLimiter(limit=5, write_limit=5, window_seconds=900)
    app.state.reset_cooldown = (
        InMemoryResetCooldown(ttl_seconds=120)
        if reset_cooldown is _UNSET or reset_cooldown is None
        else reset_cooldown
    )
    app.state.public_base_url = (
        public_base_url if public_base_url is not None else os.environ.get("PUBLIC_BASE_URL", "")
    ).rstrip("/")
    resolved_email_sender = build_email_sender_from_env() if email_sender is _UNSET else email_sender
    if resolved_email_sender is not None and not _valid_public_base_url(app.state.public_base_url):
        logger.warning("email_disabled reason=invalid_public_base_url")
        resolved_email_sender = None
    app.state.email_sender = resolved_email_sender
    app.state.templates = templates_for()

    app.state.database = Database(resolved_db)
    app.state.database.init_schema()
    app.router.add_event_handler("shutdown", lambda: app.state.database.dispose())
    app.state.session_factory = app.state.database.session_factory
    admin_path_policy = AdminPathPolicy(
        app.state.database,
        resolved_uploads,
        reserved_prefixes=router_prefixes(customer_routes.router),
    )
    resolved_admin_path = admin_path_policy.resolve(
        explicit=admin_path,
        env_path=os.environ.get("ADMIN_PATH") or os.environ.get("ADMIN_SECRET_PATH"),
    )
    app.state.admin_path = resolved_admin_path
    with app.state.database.new_session() as session:
        auth_service = AdminAuthService(session)
        reset_admin = os.environ.get("ADMIN_RESET_PASSWORD") == "1"
        bootstrapped = auth_service.bootstrap_admin(
            resolved_admin_username, resolved_admin_password, reset=reset_admin,
        )
        if bootstrapped is not None:
            logger.info("admin_bootstrapped user=%r reset=%s", bootstrapped.username, reset_admin)
        synced_admin = auth_service.sync_admin_email(resolved_admin_username)
        if synced_admin is not None:
            logger.info("admin_email_synced user=%r", synced_admin.username)
        NotificationService(session).ensure_initialized()
    logger.info(
        "app_started DB_PATH=%s UPLOAD_DIR=%s S3_BASE_URL=%s S3_BUCKET=%s S3_PREFIX=%s EMAIL_ENABLED=%s",
        resolved_db, resolved_uploads,
        getattr(s3_service, "endpoint_url", None) or "none",
        getattr(s3_service, "bucket", None) or "local",
        getattr(s3_service, "prefix", "") or "",
        app.state.email_sender is not None,
    )

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    app.mount("/uploads", StaticFiles(directory=str(resolved_uploads)), name="uploads")

    app.include_router(customer_routes.router)
    for router in (
        admin_auth_routes.router,
        admin_password_reset_routes.router,
        admin_analytics_routes.router,
        admin_order_routes.router,
        admin_menu_routes.router,
        admin_table_routes.router,
        admin_settings_routes.router,
    ):
        app.include_router(router, prefix=resolved_admin_path)

    app.add_middleware(RequestBodyLimitMiddleware, max_bytes=MAX_REQUEST_BODY_BYTES)

    img_src = " ".join(["'self'", "data:", *s3_origins])

    def _security_headers(response):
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
        return response

    @app.middleware("http")
    async def limit_and_headers(request: Request, call_next):
        path = request.url.path
        content_length = request.headers.get("content-length")
        if content_length is not None:
            try:
                too_large = int(content_length) > MAX_REQUEST_BODY_BYTES
            except ValueError:
                too_large = False
            if too_large:
                logger.warning(
                    "%s - request_too_large method=%s path=%r content_length=%s",
                    request.client.host if request.client else "unknown",
                    request.method, path, content_length,
                )
                return _security_headers(PlainTextResponse("Request body too large.", status_code=413))
        client_ip = request.client.host if request.client else "unknown"
        if not (path.startswith("/static/") or path.startswith("/uploads/")):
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
                ))
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin") or request.headers.get("referer")
            if origin:
                origin_netloc = urlsplit(origin).netloc.lower()
                if origin_netloc != request.url.netloc.lower():
                    logger.warning(
                        "%s - csrf_blocked method=%s path=%r origin=%r",
                        client_ip, request.method, path, origin_netloc,
                    )
                    return _security_headers(PlainTextResponse("Cross-site request blocked.", status_code=403))
        response = await call_next(request)
        if path.startswith("/static/") and path.endswith((".js", ".css")):
            response.headers["Cache-Control"] = "no-cache"
        return _security_headers(response)

    def _error_page(request: Request, status_code: int, message: str):
        with request.app.state.database.new_session() as session:
            return render(request, session, "error.html", {"message": message}, status_code=status_code)

    @app.exception_handler(CustomerAuthError)
    async def customer_auth_handler(request: Request, exc: CustomerAuthError):
        logger.info(
            "%s - customer_auth_denied reason=%s method=%s path=%r",
            request.client.host if request.client else "unknown",
            exc.reason, request.method, request.url.path,
        )
        if exc.reason == "login" and request.method in ("GET", "HEAD"):
            return RedirectResponse("/", status_code=303)
        message = ("This table sitting has ended — please scan the QR code on the table."
                   if exc.reason == "ended" else "Please scan the QR code on your table to continue.")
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
        return PlainTextResponse(str(exc.detail), status_code=exc.status_code)

    return app
