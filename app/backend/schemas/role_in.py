from pydantic import BaseModel, field_validator

from ..security.permissions import ALL_PERMISSIONS, with_view_permissions


class RoleIn(BaseModel):
    name: str
    description: str = ""
    permissions: list[str]

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        if not isinstance(value, str):
            raise ValueError("Role name is required.")
        cleaned = value.strip()
        if not (1 <= len(cleaned) <= 80):
            raise ValueError("Role name must be 1 to 80 characters.")
        return cleaned

    @field_validator("description")
    @classmethod
    def _description(cls, value: str) -> str:
        if value is None:
            return ""
        if not isinstance(value, str) or len(value.strip()) > 255:
            raise ValueError("Description must be at most 255 characters.")
        return value.strip()

    @field_validator("permissions")
    @classmethod
    def _permissions(cls, value: list[str]) -> list[str]:
        if not isinstance(value, list) or not value:
            raise ValueError("Select at least one permission.")
        unknown = [p for p in value if p not in ALL_PERMISSIONS]
        if unknown:
            raise ValueError(f"Unknown permission: {unknown[0]}")
        return with_view_permissions(value)
