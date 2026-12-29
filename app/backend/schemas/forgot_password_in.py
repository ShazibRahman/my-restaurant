from pydantic import BaseModel, field_validator

from ._validators import is_email


class ForgotPasswordIn(BaseModel):
    email: str

    @field_validator("email", mode="before")
    @classmethod
    def _clean_email(cls, value) -> str:
        if not isinstance(value, str):
            raise ValueError("Enter a valid email address.")
        cleaned = value.strip().lower()
        if not is_email(cleaned):
            raise ValueError("Enter a valid email address.")
        return cleaned
