from pydantic import BaseModel, field_validator

from ._validators import qty_map_from_form


class ItemsUpdateIn(BaseModel):
    items: dict[int, int]

    @field_validator("items", mode="before")
    @classmethod
    def _parse_items(cls, v):
        return qty_map_from_form(v, "item_")
