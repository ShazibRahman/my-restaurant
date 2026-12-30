from pydantic import BaseModel, field_validator, model_validator

from .out_model import OutModel


class AdminUserOut(OutModel):
    id: int
    name: str | None = None
    username: str
    is_super_admin: bool = False
    role_id: int | None = None
    session_version: int
    last_login_at: int | None


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str

    @field_validator("current_password")
    @classmethod
    def _current(cls, v: str) -> str:
        if not isinstance(v, str) or not v:
            raise ValueError("Enter your current credential.")
        return v

    @model_validator(mode="after")
    def _check_new(self):
        if len(self.new_password) < 8:
            raise ValueError("New credential must be at least 8 characters.")
        if len(self.new_password) > 128:
            raise ValueError("New credential must be at most 128 characters.")
        if self.new_password != self.confirm_password:
            raise ValueError("New password and confirmation do not match.")
        return self
