from decimal import Decimal, InvalidOperation
import re

from ..models import MAX_ID

_REQUEST_ID_RE = re.compile(r"[A-Za-z0-9_-]{16,64}")
_LEGACY_USERNAME_RE = re.compile(r"[a-z0-9._-]{1,64}")
_EMAIL_RE = re.compile(
    r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    r"(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+"
)


def is_valid_id(value) -> bool:
    return type(value) is int and 1 <= value <= MAX_ID


def require_id(value, exc_class) -> int:
    if not is_valid_id(value):
        raise exc_class("Invalid identifier.")
    return value


def clean_request_id(value) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError("Invalid order request.")
    cleaned = value.strip()
    if not _REQUEST_ID_RE.fullmatch(cleaned):
        raise ValueError("Invalid order request.")
    return cleaned


def clean_name(value) -> str:
    if not isinstance(value, str):
        raise ValueError("Name is required.")
    cleaned = value.strip()
    if not (1 <= len(cleaned) <= 100):
        raise ValueError("Name must be 1 to 100 characters.")
    return cleaned


def price_to_cents(value) -> int:
    if type(value) is int:
        cents = value
    elif isinstance(value, str):
        try:
            d = Decimal(value.strip())
        except (InvalidOperation, ValueError):
            raise ValueError("Enter a valid price, e.g. 25.50.") from None
        if not d.is_finite():
            raise ValueError("Enter a valid price, e.g. 25.50.")
        scaled = d * 100
        if scaled != scaled.to_integral_value():
            raise ValueError("Price can have at most 2 decimal places.")
        cents = int(scaled)
    else:
        raise ValueError("Enter a valid price.")
    if not (0 <= cents <= 10_000_000):
        raise ValueError("Price must be between 0 and 100000.")
    return cents


def qty_map_from_form(value, prefix: str) -> dict[int, int]:
    if not isinstance(value, dict) or len(value) > 10_000:
        raise ValueError("Invalid item update.")
    prefixed_keys = [k for k in value if isinstance(k, str) and k.startswith(prefix)]
    if prefixed_keys:
        raw_pairs = [(k[len(prefix):], value[k]) for k in prefixed_keys]
    else:
        raw_pairs = list(value.items())

    result: dict[int, int] = {}
    for raw_key, raw_val in raw_pairs:
        if isinstance(raw_key, bool) or not isinstance(raw_key, (int, str)):
            raise ValueError("Invalid item id in form.")
        s_key = str(raw_key).strip()
        if not s_key.isdigit():
            raise ValueError("Invalid item id in form.")
        item_id = int(s_key)
        if not (1 <= item_id <= MAX_ID):
            raise ValueError("Invalid item id.")
        if isinstance(raw_val, str):
            text = raw_val.strip()
            if text == "":
                qty = 0
            else:
                try:
                    qty = int(text)
                except ValueError:
                    raise ValueError("Quantity must be a whole number.") from None
        elif type(raw_val) is int:
            qty = raw_val
        else:
            raise ValueError("Quantity must be a whole number.")
        if not (0 <= qty <= 20):
            raise ValueError("Quantity must be between 0 and 20.")
        result[item_id] = qty
    return result


def is_email(value) -> bool:
    return isinstance(value, str) and len(value) <= 254 and bool(_EMAIL_RE.fullmatch(value))


def clean_admin_identity(value) -> str:
    if not isinstance(value, str):
        raise ValueError("Enter a valid email address.")
    cleaned = value.strip().lower()
    if is_email(cleaned) or _LEGACY_USERNAME_RE.fullmatch(cleaned):
        return cleaned
    raise ValueError("Enter a valid email address.")
