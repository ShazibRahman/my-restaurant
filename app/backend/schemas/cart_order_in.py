import json

from pydantic import BaseModel, field_validator

from ..models import MAX_ID
from ._validators import clean_request_id


class CartOrderIn(BaseModel):
    items: dict[int, int]
    request_id: str | None = None

    @field_validator("request_id", mode="before")
    @classmethod
    def _clean_request_id(cls, v):
        return clean_request_id(v)

    @field_validator("items", mode="before")
    @classmethod
    def _parse_items(cls, v):
        if isinstance(v, str):
            try:
                v = json.loads(v)
            except (json.JSONDecodeError, ValueError):
                raise ValueError("Cart data is invalid.") from None
        if not isinstance(v, dict) or not (1 <= len(v) <= 50):
            raise ValueError("Choose 1 to 50 items.")
        result = {}
        for k, qty in v.items():
            if isinstance(k, bool):
                raise ValueError("Invalid item id.")
            try:
                item_id = int(k)
            except (TypeError, ValueError, OverflowError):
                raise ValueError("Invalid item id.") from None
            if not (1 <= item_id <= MAX_ID) or type(qty) is not int or not (1 <= qty <= 20):
                raise ValueError("Item quantities must be whole numbers between 1 and 20.")
            result[item_id] = qty
        return result
