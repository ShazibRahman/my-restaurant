"""Admin bootstrap and admin-path environment configuration."""

import os


class AdminConfig:
    def __init__(self, username: str | None, password: str | None,
                 env_path: str | None, reset_password: bool):
        self.username = username
        self.password = password
        self.env_path = env_path
        self.reset_password = reset_password

    @classmethod
    def from_env(cls, *, username: str | None = None, password: str | None = None) -> "AdminConfig":
        return cls(
            username=username if username is not None else os.environ.get("ADMIN_USERNAME"),
            password=password if password is not None else os.environ.get("ADMIN_PASSWORD"),
            env_path=os.environ.get("ADMIN_PATH") or os.environ.get("ADMIN_SECRET_PATH"),
            reset_password=os.environ.get("ADMIN_RESET_PASSWORD") == "1",
        )
