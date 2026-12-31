"""Composition root: wires backend database/services into the FastAPI web layer."""

import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .backend.config.account_tokens import AccountTokenConfig
from .backend.config.admin import AdminConfig
from .backend.config.bot_blocker import BotBlockerConfig
from .backend.config.image_cleanup import image_cleanup_grace_seconds
from .backend.config.paths import resolve_db_path, resolve_upload_dir
from .backend.config.public_url import resolve_public_base_url, valid_public_base_url
from .backend.config.rate_limit import RateLimitConfig
from .backend.config.s3 import build_s3_image_service
from .backend.config.timezone import restaurant_timezone
from .backend.config.secret import resolve_secret_key
from .backend.database import Database
from .backend.emailing import build_email_sender_from_env
from .backend.jobs import JOBS
from .backend.locks import build_job_lock_from_env
from .backend.media import ImageStore
from .backend.scheduler import Scheduler
from .backend.security import BotBlocker, InMemoryResetCooldown, LoginThrottle, RateLimiter, RequestLimiter
from .backend.services import AdminAuthService, NotificationService
from .backend.services.admin_path_policy import AdminPathPolicy, router_prefixes
from .web.rendering import STATIC_DIR, templates_for
from .web.edge import install_edge_policy
from .web.routes import (
    admin_analytics_routes,
    admin_auth_routes,
    admin_menu_routes,
    admin_order_routes,
    admin_password_reset_routes,
    admin_role_routes,
    admin_settings_routes,
    admin_table_routes,
    admin_user_routes,
    customer_routes,
)

logger = logging.getLogger("restaurant")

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
    rate_limit_config: RateLimitConfig | None = None,
) -> FastAPI:
    resolved_db = resolve_db_path(db_path)
    resolved_uploads = resolve_upload_dir(upload_dir)
    resolved_uploads.mkdir(parents=True, exist_ok=True)
    key = resolve_secret_key(secret_key, resolved_db)

    app = FastAPI(title="My Restaurant", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.upload_dir = resolved_uploads
    s3_service = build_s3_image_service() if s3_image_service is _UNSET else s3_image_service
    app.state.image_store = ImageStore(resolved_uploads, s3_service)
    s3_origins = app.state.image_store.origins()
    app.state.secret_key = key
    admin_config = AdminConfig.from_env(username=admin_username, password=admin_password)
    resolved_rate_limit = rate_limit_config or RateLimitConfig.from_env()
    app.state.rate_limit_config = resolved_rate_limit
    app.state.rate_limiter = RateLimiter(max_entries=resolved_rate_limit.max_entries)
    app.state.login_throttle = LoginThrottle(
        max_attempts=resolved_rate_limit.failed_login_limit,
        window_seconds=resolved_rate_limit.failed_login_window_seconds,
        lock_seconds=resolved_rate_limit.failed_login_lock_seconds,
    )
    app.state.request_limiter = RequestLimiter(
        limit=resolved_rate_limit.global_read_limit,
        write_limit=resolved_rate_limit.global_write_limit,
        window_seconds=resolved_rate_limit.global_window_seconds,
    )
    bot_config = BotBlockerConfig.from_env()
    app.state.bot_blocker = BotBlocker(
        threshold=bot_config.threshold,
        window_seconds=bot_config.window_seconds,
        ban_seconds=bot_config.ban_seconds,
    )
    app.state.password_reset_limiter = RequestLimiter(limit=5, write_limit=5, window_seconds=900)
    app.state.reset_cooldown = (
        InMemoryResetCooldown(ttl_seconds=120)
        if reset_cooldown is _UNSET or reset_cooldown is None
        else reset_cooldown
    )
    app.state.public_base_url = resolve_public_base_url(public_base_url)
    app.state.image_cleanup_grace_seconds = image_cleanup_grace_seconds()
    app.state.restaurant_timezone = restaurant_timezone()
    app.state.account_token_config = AccountTokenConfig.from_env()
    app.state.account_email_cooldown = InMemoryResetCooldown(
        ttl_seconds=app.state.account_token_config.email_cooldown_seconds
    )
    resolved_email_sender = build_email_sender_from_env() if email_sender is _UNSET else email_sender
    if resolved_email_sender is not None and not valid_public_base_url(app.state.public_base_url):
        logger.warning("email_disabled reason=invalid_public_base_url")
        resolved_email_sender = None
    app.state.email_sender = resolved_email_sender
    app.state.templates = templates_for(app.state.restaurant_timezone)

    app.state.database = Database(resolved_db)
    app.state.database.init_schema()
    app.router.add_event_handler("shutdown", lambda: app.state.database.dispose())
    app.state.session_factory = app.state.database.session_factory
    app.state.job_lock = build_job_lock_from_env(Path(resolved_db).resolve().parent)
    scheduler = Scheduler(
        app, jobs=JOBS, lock=app.state.job_lock, tz=app.state.restaurant_timezone,
    )
    app.state.scheduler = scheduler
    app.router.add_event_handler("shutdown", scheduler.stop)
    admin_path_policy = AdminPathPolicy(
        app.state.database,
        resolved_uploads,
        reserved_prefixes=router_prefixes(customer_routes.router),
    )
    resolved_admin_path = admin_path_policy.resolve(
        explicit=admin_path,
        env_path=admin_config.env_path,
    )
    app.state.admin_path = resolved_admin_path
    with app.state.database.new_session() as session:
        auth_service = AdminAuthService(session)
        reset_admin = admin_config.reset_password
        bootstrapped = auth_service.bootstrap_admin(
            admin_config.username, admin_config.password, reset=reset_admin,
        )
        if bootstrapped is not None:
            logger.info("admin_bootstrapped user=%r reset=%s", bootstrapped.username, reset_admin)
        synced_admin = auth_service.sync_admin_email(admin_config.username)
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
        admin_role_routes.router,
        admin_user_routes.router,
        admin_table_routes.router,
        admin_settings_routes.router,
    ):
        app.include_router(router, prefix=resolved_admin_path)

    install_edge_policy(app, s3_origins=s3_origins)
    return app
