"""Admin-path startup policy: normalize, reserve, persist, and write the note file."""

import logging
import os
import re
import secrets
from pathlib import Path

from ..database import immediate_begin
from ..repositories import SettingsRepository

logger = logging.getLogger("restaurant.admin_path")

_ADMIN_PATH_RE = re.compile(r"/[A-Za-z0-9._~-]+(?:/[A-Za-z0-9._~-]+)*")
_BASE_RESERVED = frozenset({"static", "uploads", "login", "favicon.ico", "robots.txt", "sitemap.xml"})


def router_prefixes(*routers) -> set[str]:
    prefixes: set[str] = set()
    for router in routers:
        for route in getattr(router, "routes", ()):
            path = getattr(route, "path", "")
            first = path.lstrip("/").split("/", 1)[0].lower()
            if first:
                prefixes.add(first)
    return prefixes


class AdminPathPolicy:
    def __init__(self, database, upload_dir: Path, reserved_prefixes=()):
        self.database = database
        self.upload_dir = Path(upload_dir)
        self.reserved_prefixes = _BASE_RESERVED | {
            str(prefix).lower() for prefix in reserved_prefixes if prefix
        }

    def normalize(self, value) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Admin path must be a non-empty URL path, e.g. /staff-abc123.")
        path = value.strip()
        if not path.startswith("/"):
            path = "/" + path
        path = path.rstrip("/")
        if not path or path == "/" or len(path) > 80 or not _ADMIN_PATH_RE.fullmatch(path):
            raise ValueError("Admin path must use letters, numbers, . _ ~ - and slashes only (max 80 chars).")
        segments = path.strip("/").split("/")
        if any(segment in (".", "..") for segment in segments):
            raise ValueError("Admin path must not contain dot segments.")
        first_segment = segments[0].lower()
        if first_segment in self.reserved_prefixes:
            raise ValueError("Admin path must not collide with application routes.")
        return path

    def _write_note(self, path: str) -> None:
        note_path = self.upload_dir.resolve().parent / "admin_path.txt"
        try:
            tmp_path = note_path.with_name(f".admin_path.{os.getpid()}.tmp")
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(path + "\n")
            os.replace(tmp_path, note_path)
            os.chmod(note_path, 0o600)
        except OSError as exc:
            logger.warning("admin_path_note_write_failed error=%s", exc)

    def _persist(self, path: str) -> None:
        with self.database.new_session() as session:
            repo = SettingsRepository(session)
            with immediate_begin(session):
                repo.set("admin_path", path)

    def resolve(self, *, explicit: str | None = None, env_path: str | None = None) -> str:
        source = "generated"
        if explicit is not None:
            path = self.normalize(explicit)
            persist = True
            source = "explicit"
        elif env_path:
            path = self.normalize(env_path)
            persist = True
            source = "env"
        else:
            with self.database.new_session() as session:
                repo = SettingsRepository(session)
                with immediate_begin(session):
                    row = repo.get("admin_path")
                    path = None
                    if row is not None and row.value:
                        try:
                            path = self.normalize(row.value)
                            source = "persisted"
                        except ValueError:
                            logger.warning("admin_path_invalid_persisted_regenerated")
                    if path is None:
                        path = "/staff-" + secrets.token_urlsafe(18)
                        repo.set("admin_path", path)
            persist = False
        if persist:
            self._persist(path)
        self._write_note(path)
        logger.info("admin_path_resolved source=%s", source)
        return path
