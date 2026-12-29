from pydantic import BaseModel, Field, field_validator

from ._validators import clean_name


class CategoryIn(BaseModel):
    name: str
    sort_order: int = Field(default=0, ge=-1_000_000, le=1_000_000)
    is_active: bool = True

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return clean_name(v)

    @field_validator("sort_order", mode="before")
    @classmethod
    def _no_bool_sort(cls, v):
        if isinstance(v, bool):
            raise ValueError("Invalid sort order.")
        return v
