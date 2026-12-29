from pydantic import BaseModel, field_validator

from ._validators import clean_name


class TableIn(BaseModel):
    name: str

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        return clean_name(v)
