"""Rate-limit policy configuration seam."""

import os

from ..security.rate_limit_policy import RateLimitPolicy


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return int(raw)


def _env_policy(prefix: str, name: str, limit: int, window: int) -> RateLimitPolicy:
    return RateLimitPolicy(
        name,
        _env_int(f"{prefix}_LIMIT", limit),
        _env_int(f"{prefix}_WINDOW", window),
    )


class RateLimitConfig:
    def __init__(
        self,
        *,
        customer_menu: RateLimitPolicy | None = None,
        order_place_session: RateLimitPolicy | None = None,
        order_place_table: RateLimitPolicy | None = None,
        order_modify_session: RateLimitPolicy | None = None,
        order_modify_table: RateLimitPolicy | None = None,
        staff_requests: RateLimitPolicy | None = None,
        super_admin_requests: RateLimitPolicy | None = None,
        invalid_qr: RateLimitPolicy | None = None,
        max_entries: int = 10_000,
        global_read_limit: int = 240,
        global_write_limit: int = 60,
        global_window_seconds: int = 60,
        failed_login_limit: int = 5,
        failed_login_window_seconds: int = 300,
        failed_login_lock_seconds: int = 300,
    ):
        self.customer_menu = customer_menu or RateLimitPolicy("customer_menu", 60, 60)
        self.order_place_session = order_place_session or RateLimitPolicy("order_place_session", 3, 60)
        self.order_place_table = order_place_table or RateLimitPolicy("order_place_table", 10, 60)
        self.order_modify_session = order_modify_session or RateLimitPolicy("order_modify_session", 30, 60)
        self.order_modify_table = order_modify_table or RateLimitPolicy("order_modify_table", 60, 60)
        self.staff_requests = staff_requests or RateLimitPolicy("staff_requests", 120, 60)
        self.super_admin_requests = super_admin_requests or RateLimitPolicy("super_admin_requests", 120, 60)
        self.invalid_qr = invalid_qr or RateLimitPolicy("invalid_qr", 10, 60)
        self.max_entries = max_entries
        self.global_read_limit = global_read_limit
        self.global_write_limit = global_write_limit
        self.global_window_seconds = global_window_seconds
        self.failed_login_limit = failed_login_limit
        self.failed_login_window_seconds = failed_login_window_seconds
        self.failed_login_lock_seconds = failed_login_lock_seconds
        if self.max_entries < 1:
            raise ValueError("max_entries must be positive")
        if self.global_read_limit < 1 or self.global_write_limit < 1 or self.global_window_seconds < 1:
            raise ValueError("global rate-limit values must be positive")
        if (
            self.failed_login_limit < 1
            or self.failed_login_window_seconds < 1
            or self.failed_login_lock_seconds < 1
        ):
            raise ValueError("failed-login rate-limit values must be positive")

    @classmethod
    def from_env(cls) -> "RateLimitConfig":
        return cls(
            customer_menu=_env_policy(
                "RATE_LIMIT_CUSTOMER_MENU", "customer_menu", 60, 60
            ),
            order_place_session=_env_policy(
                "RATE_LIMIT_ORDER_PLACE_SESSION", "order_place_session", 3, 60
            ),
            order_place_table=_env_policy(
                "RATE_LIMIT_ORDER_PLACE_TABLE", "order_place_table", 10, 60
            ),
            order_modify_session=_env_policy(
                "RATE_LIMIT_ORDER_MODIFY_SESSION", "order_modify_session", 30, 60
            ),
            order_modify_table=_env_policy(
                "RATE_LIMIT_ORDER_MODIFY_TABLE", "order_modify_table", 60, 60
            ),
            staff_requests=_env_policy(
                "RATE_LIMIT_STAFF_REQUESTS", "staff_requests", 120, 60
            ),
            super_admin_requests=_env_policy(
                "RATE_LIMIT_SUPER_ADMIN_REQUESTS", "super_admin_requests", 120, 60
            ),
            invalid_qr=_env_policy("RATE_LIMIT_INVALID_QR", "invalid_qr", 10, 60),
            max_entries=_env_int("RATE_LIMIT_MAX_ENTRIES", 10_000),
            global_read_limit=_env_int("RATE_LIMIT_GLOBAL_IP_READ", 240),
            global_write_limit=_env_int("RATE_LIMIT_GLOBAL_IP_WRITE", 60),
            global_window_seconds=_env_int("RATE_LIMIT_GLOBAL_IP_WINDOW", 60),
            failed_login_limit=_env_int("RATE_LIMIT_FAILED_LOGIN_LIMIT", 5),
            failed_login_window_seconds=_env_int("RATE_LIMIT_FAILED_LOGIN_WINDOW", 300),
            failed_login_lock_seconds=_env_int("RATE_LIMIT_FAILED_LOGIN_LOCK", 300),
        )
