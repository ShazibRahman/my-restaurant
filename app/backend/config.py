"""Environment configuration and startup factories."""

import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

from .media import S3ImageService

_ENV_FILE = Path(__file__).resolve().parent.parent.parent / ".env"
MAX_REQUEST_BODY_BYTES = 8 * 1024 * 1024


def load_env_file(path: str | Path | None = None) -> None:
    load_dotenv(dotenv_path=path or _ENV_FILE, override=False)


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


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


def valid_public_base_url(value: str) -> bool:
    if not value or any(char.isspace() for char in value):
        return False
    if any(char in '<>"\'' for char in value):
        return False
    try:
        parsed = urlsplit(value)
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    if parsed.query or parsed.fragment:
        return False
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-:[]")
    if any(char not in allowed for char in parsed.netloc) or parsed.netloc.endswith(":"):
        return False
    return True


def build_s3_image_service():
    endpoint = os.environ.get("S3_BASE_URL", "").strip()
    bucket = os.environ.get("S3_BUCKET", "").strip()
    access_key = os.environ.get("S3_ACCESS_KEY", "").strip()
    secret_key = os.environ.get("S3_SECRET_KEY", "").strip()
    if not any((endpoint, bucket, access_key, secret_key)):
        return None
    if not all((endpoint, bucket, access_key, secret_key)):
        raise RuntimeError(
            "S3 storage configuration is incomplete: set S3_BASE_URL, S3_BUCKET, "
            "S3_ACCESS_KEY, and S3_SECRET_KEY."
        )
    return S3ImageService(
        endpoint_url=endpoint,
        bucket=bucket,
        access_key=access_key,
        secret_key=secret_key,
        region=os.environ.get("S3_REGION", "us-east-1").strip() or "us-east-1",
        public_base_url=os.environ.get("S3_PUBLIC_BASE_URL", "").strip() or None,
        prefix=os.environ.get("S3_PREFIX", "").strip(),
    )
