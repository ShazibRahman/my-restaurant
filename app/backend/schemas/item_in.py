from pydantic import BaseModel, Field, field_validator, model_validator

from ..models import MAX_ID
from ._validators import clean_name, price_to_cents


class ItemIn(BaseModel):
    category_id: int = Field(gt=0, le=MAX_ID)
    name: str
    description: str = Field(default="", max_length=500)
    price_cents: int = Field(ge=0, le=10_000_000)
    is_veg: bool = False
    is_available: bool = True

    @model_validator(mode="before")
    @classmethod
    def _coerce_price(cls, data):
        if isinstance(data, dict):
            data = dict(data)
            raw = data["price_cents"] if "price_cents" in data else data.get("price")
            data["price_cents"] = price_to_cents(raw)
            data.pop("price", None)
        return data

    @field_validator("category_id", mode="before")
    @classmethod
    def _no_bool_category(cls, v):
        if isinstance(v, bool):
            raise ValueError("Invalid category.")
        return v

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return clean_name(v)
