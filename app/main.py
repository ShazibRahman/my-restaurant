"""Composition root: wires backend database/services into the FastAPI web layer."""

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .backend.config import (
    MAX_REQUEST_BODY_BYTES,
    build_s3_image_service,
    load_env_file,
    load_or_create_secret,
    required_env,
    valid_public_base_url,
)
from .backend.database import Database
from .backend.emailing import build_email_sender_from_env
from .backend.media import ImageStore
from .backend.security import BotBlocker, InMemoryResetCooldown, LoginThrottle, RequestLimiter
from .backend.services import AdminAuthService, NotificationService
from .backend.services.admin_path_policy import AdminPathPolicy, router_prefixes
from .web.dependencies import STATIC_DIR, templates_for
from .web.edge import install_edge_policy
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

# Compatibility imports for callers that import these from app.main.
_load_or_create_secret = load_or_create_secret
_build_s3_image_service = build_s3_image_service

_UNSET = object()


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
    resolved_db = str(db_path if db_path is not None else required_env("DB_PATH"))
    resolved_uploads = Path(upload_dir if upload_dir is not None else required_env("UPLOAD_DIR"))
    resolved_uploads.mkdir(parents=True, exist_ok=True)

    if secret_key is not None:
        key = secret_key
    else:
        env_secret = os.environ.get("SECRET_KEY", "").strip()
        key = env_secret.encode("utf-8") if env_secret else load_or_create_secret(resolved_db)
    if len(key) < 32:
        raise RuntimeError("SECRET_KEY must be at least 32 bytes.")

    app = FastAPI(title="My Restaurant", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.upload_dir = resolved_uploads
    s3_service = build_s3_image_service() if s3_image_service is _UNSET else s3_image_service
    app.state.image_store = ImageStore(resolved_uploads, s3_service)
    s3_origins = app.state.image_store.origins()
    app.state.secret_key = key
    resolved_admin_username = (
        admin_username if admin_username is not None else os.environ.get("ADMIN_USERNAME")
    )
    resolved_admin_password = admin_password if admin_password is not None else os.environ.get("ADMIN_PASSWORD")
    app.state.login_throttle = LoginThrottle()
    app.state.request_limiter = RequestLimiter()
    app.state.bot_blocker = BotBlocker(
        threshold=int(os.environ.get("BOT_404_THRESHOLD", "15")),
        window_seconds=int(os.environ.get("BOT_404_WINDOW", "300")),
        ban_seconds=int(os.environ.get("BOT_404_BAN", "3600")),
    )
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
    if resolved_email_sender is not None and not valid_public_base_url(app.state.public_base_url):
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

    install_edge_policy(app, s3_origins=s3_origins)
    return app
