"""Raised when shared rate-limit storage cannot answer safely."""

from .app_error import AppError


class RateLimitUnavailableError(AppError):
    """Rate-limit/cooldown state could not be read or written."""
