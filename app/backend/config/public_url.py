"""PUBLIC_BASE_URL resolution and validation."""

import os
from urllib.parse import urlsplit


def resolve_public_base_url(explicit: str | None = None) -> str:
    value = explicit if explicit is not None else os.environ.get("PUBLIC_BASE_URL", "")
    return value.rstrip("/")


def valid_public_base_url(value: str) -> bool:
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
