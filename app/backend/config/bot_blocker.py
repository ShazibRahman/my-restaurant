"""Bot-blocker environment configuration."""

import os


class BotBlockerConfig:
    def __init__(self, threshold: int, window_seconds: int, ban_seconds: int):
        self.threshold = threshold
        self.window_seconds = window_seconds
        self.ban_seconds = ban_seconds

    @classmethod
    def from_env(cls) -> "BotBlockerConfig":
        return cls(
            threshold=int(os.environ.get("BOT_404_THRESHOLD", "15")),
            window_seconds=int(os.environ.get("BOT_404_WINDOW", "300")),
            ban_seconds=int(os.environ.get("BOT_404_BAN", "3600")),
        )
