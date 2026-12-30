"""Shared environment helpers and limits."""

import os
from pathlib import Path

from dotenv import load_dotenv

_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
MAX_REQUEST_BODY_BYTES = 8 * 1024 * 1024


def load_env_file(path: str | Path | None = None) -> None:
    load_dotenv(dotenv_path=path or _ENV_FILE, override=False)


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


__all__ = [
    "MAX_REQUEST_BODY_BYTES",
    "load_env_file",
    "required_env",
]
