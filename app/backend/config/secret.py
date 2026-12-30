"""SECRET_KEY and generated secret-file configuration."""

import os
import secrets
import time
from pathlib import Path


def load_or_create_secret(db_path: str) -> bytes:
    key_path = Path(db_path).resolve().parent / "secret.key"
    key_path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(100):
        if key_path.exists():
            try:
                data = key_path.read_bytes()
            except OSError:
                data = b""
            if len(data) >= 32:
                return data
            time.sleep(0.02)
            continue
        try:
            fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            time.sleep(0.02)
            continue
        token = secrets.token_hex(32).encode()
        try:
            os.write(fd, token)
            os.fsync(fd)
        finally:
            os.close(fd)
        try:
            os.chmod(key_path, 0o600)
        except OSError:
            pass
        return token
    data = key_path.read_bytes()
    if len(data) < 32:
        raise RuntimeError("Could not initialize secret.key safely.")
    return data


def resolve_secret_key(explicit: bytes | None, db_path: str) -> bytes:
    if explicit is not None:
        key = explicit
    else:
        env_secret = os.environ.get("SECRET_KEY", "").strip()
        key = env_secret.encode("utf-8") if env_secret else load_or_create_secret(db_path)
    if len(key) < 32:
        raise RuntimeError("SECRET_KEY must be at least 32 bytes.")
    return key
