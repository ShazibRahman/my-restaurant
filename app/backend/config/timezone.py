"""Restaurant timezone environment configuration."""

import os
from zoneinfo import ZoneInfo

DEFAULT_RESTAURANT_TIMEZONE = "Asia/Kolkata"


def restaurant_timezone() -> ZoneInfo:
    key = os.environ.get("RESTAURANT_TIMEZONE", "").strip() or DEFAULT_RESTAURANT_TIMEZONE
    return ZoneInfo(key)
