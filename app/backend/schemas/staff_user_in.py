from pydantic import BaseModel, field_validator

from ._validators import clean_name, is_email


class StaffUserIn(BaseModel):
    name: str
    username: str
    role_id: int

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        return clean_name(value)

    @field_validator("username")
    @classmethod
    def _username(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("Enter a valid email address.")
        cleaned = value.strip().lower()
        if not is_email(cleaned):
            raise ValueError("Enter a valid email address.")
        return cleaned

    @field_validator("role_id")
    @classmethod
    def _role_id(cls, value: int) -> int:
        if type(value) is not int or value < 1:
            raise ValueError("Select a role.")
        return value
