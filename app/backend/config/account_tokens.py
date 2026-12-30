"""Account setup/reset token lifetimes."""

import os


def _positive_seconds(name: str, default: int) -> int:
    raw = os.environ.get(name, str(default)).strip()
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a positive integer number of seconds.") from None
    if value <= 0:
        raise ValueError(f"{name} must be a positive integer number of seconds.")
    return value


class AccountTokenConfig:
    def __init__(self, setup_ttl_seconds: int, reset_ttl_seconds: int,
                 email_cooldown_seconds: int = 900):
        self.setup_ttl_seconds = int(setup_ttl_seconds)
        self.reset_ttl_seconds = int(reset_ttl_seconds)
        self.email_cooldown_seconds = int(email_cooldown_seconds)

    @classmethod
    def from_env(cls) -> "AccountTokenConfig":
        return cls(
            setup_ttl_seconds=_positive_seconds("ACCOUNT_SETUP_TTL_SECONDS", 86400),
            reset_ttl_seconds=_positive_seconds("ACCOUNT_RESET_TTL_SECONDS", 1800),
            email_cooldown_seconds=_positive_seconds("ACCOUNT_EMAIL_COOLDOWN_SECONDS", 900),
        )

    def ttl_seconds(self, purpose: str) -> int:
        return self.setup_ttl_seconds if purpose == "activation" else self.reset_ttl_seconds

    def describe(self, purpose: str) -> str:
        seconds = self.ttl_seconds(purpose)
        if seconds % 3600 == 0:
            count = seconds // 3600
            return f"{count} hour" + ("" if count == 1 else "s")
        if seconds % 60 == 0:
            count = seconds // 60
            return f"{count} minute" + ("" if count == 1 else "s")
        return f"{seconds} second" + ("" if seconds == 1 else "s")
