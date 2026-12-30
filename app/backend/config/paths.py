"""Startup filesystem path configuration."""

from pathlib import Path

from . import required_env


def resolve_db_path(db_path: str | Path | None = None) -> str:
    return str(db_path if db_path is not None else required_env("DB_PATH"))


def resolve_upload_dir(upload_dir: str | Path | None = None) -> Path:
    return Path(upload_dir if upload_dir is not None else required_env("UPLOAD_DIR"))
