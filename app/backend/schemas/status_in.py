from pydantic import BaseModel, field_validator

from ..models import OrderStatus

_STATUS_VALUES = {s.value for s in OrderStatus}


class StatusIn(BaseModel):
    status: str

    @field_validator("status")
    @classmethod
    def _check_status(cls, v: str) -> str:
        if v not in _STATUS_VALUES:
            raise ValueError("Unknown order status.")
        return v
