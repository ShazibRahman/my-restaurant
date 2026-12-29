from pydantic import BaseModel, model_validator


class PasswordResetIn(BaseModel):
    new_password: str
    confirm_password: str

    @model_validator(mode="after")
    def _check_new(self):
        if len(self.new_password) < 8:
            raise ValueError("New password must be at least 8 characters.")
        if len(self.new_password) > 128:
            raise ValueError("New password must be at most 128 characters.")
        if self.new_password != self.confirm_password:
            raise ValueError("New passwords do not match.")
        return self
