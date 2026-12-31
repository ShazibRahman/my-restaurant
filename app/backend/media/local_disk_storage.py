"""Local-disk storage adapter for menu images."""

import logging
from pathlib import Path

from .image_service import is_managed_image_name, thumb_name

logger = logging.getLogger("restaurant.media")


class LocalDiskStorage:
    name = "local"

    def __init__(self, upload_dir: Path):
        self.upload_dir = Path(upload_dir)

    def put(self, filename: str, data: bytes) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        (self.upload_dir / filename).write_bytes(data)

    def delete(self, filename: str) -> None:
        (self.upload_dir / filename).unlink(missing_ok=True)

    def list_files(self) -> list[tuple[str, float | None]]:
        if not self.upload_dir.exists():
            return []
        try:
            paths = list(self.upload_dir.iterdir())
        except OSError as exc:
            logger.warning("local_list_failed dir=%s error=%s", self.upload_dir, exc)
            return []
        files: list[tuple[str, float | None]] = []
        for path in paths:
            if not path.is_file() or not is_managed_image_name(path.name):
                continue
            try:
                files.append((path.name, path.stat().st_mtime))
            except OSError:
                continue
        return files

    def url(self, filename: str, *, thumb: bool = False) -> str:
        if thumb:
            candidate = thumb_name(filename)
            if (self.upload_dir / candidate).exists():
                return f"/uploads/{candidate}"
        return f"/uploads/{filename}"

    def origins(self) -> list[str]:
        return []
