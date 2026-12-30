"""Image-cleanup grace-period configuration."""

import math
import os

_DEFAULT_GRACE_SECONDS = 3600.0


def image_cleanup_grace_seconds() -> float:
    raw = os.environ.get("IMAGE_CLEANUP_GRACE_SECONDS", str(_DEFAULT_GRACE_SECONDS)).strip()
    try:
        value = float(raw)
    except ValueError:
        return _DEFAULT_GRACE_SECONDS
    return value if math.isfinite(value) and value >= 0 else _DEFAULT_GRACE_SECONDS
