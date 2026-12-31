"""Deep image-storage module: image policy with local/S3 storage adapters."""

import logging
import secrets
import time
from pathlib import Path

from .image_service import (
    ImageService,
    is_valid_image_name,
    thumb_name,
)
from .local_disk_storage import LocalDiskStorage
from .s3_service import S3ImageService
from .storage_adapter import StorageAdapter

logger = logging.getLogger("restaurant.media")


class ImageStore:
    MAX_IMAGE_BYTES = ImageService.MAX_IMAGE_BYTES

    def __init__(self, upload_dir: Path, s3: S3ImageService | None = None):
        self.upload_dir = Path(upload_dir)
        self.s3 = s3
        self.local = LocalDiskStorage(self.upload_dir)
        self.storage: StorageAdapter = s3 if s3 is not None else self.local
        self._cleanup_adapters: list[StorageAdapter] = (
            [self.storage, self.local] if s3 is not None else [self.local]
        )

    def save(self, data: bytes | None) -> str | None:
        if data is None:
            return None
        card, thumb = ImageService.render_square_jpeg_variants(data, [
            (ImageService.CARD_SIZE, ImageService.CARD_QUALITY),
            (ImageService.THUMB_SIZE, ImageService.THUMB_QUALITY),
        ])
        filename = secrets.token_hex(16) + ".jpg"
        files = ((filename, card), (thumb_name(filename), thumb))
        try:
            for name, content in files:
                self.storage.put(name, content)
        except BaseException as exc:
            for name, _content in files:
                try:
                    self.storage.delete(name)
                except Exception as delete_exc:
                    logger.warning(
                        "image_delete_failed adapter=%s file=%s error=%s",
                        self.storage.name, name, delete_exc,
                    )
            if isinstance(exc, Exception):
                raise RuntimeError("Could not store image.") from exc
            raise
        return filename

    def remove(self, filename: str | None) -> None:
        if not is_valid_image_name(filename):
            return
        for name in (filename, thumb_name(filename)):
            try:
                self.storage.delete(name)
            except Exception as exc:
                logger.warning(
                    "image_delete_failed adapter=%s file=%s error=%s",
                    self.storage.name, name, exc,
                )

    def url(self, filename: str, *, thumb: bool = False) -> str:
        if not filename:
            return ""
        return self.storage.url(filename, thumb=thumb)

    def origins(self) -> list[str]:
        return self.storage.origins()

    @staticmethod
    def expected_names(referenced: set[str]) -> set[str]:
        expected = set()
        for filename in referenced:
            if is_valid_image_name(filename):
                expected.add(filename)
                expected.add(thumb_name(filename))
        return expected

    def cleanup_orphans(self, referenced: set[str], *, grace_seconds: float = 0,
                        as_of: float | None = None) -> list[str]:
        expected = self.expected_names(referenced)
        cutoff = (time.time() if as_of is None else as_of) - max(0.0, grace_seconds)
        removed: list[str] = []
        for adapter in self._cleanup_adapters:
            try:
                files = adapter.list_files()
            except Exception as exc:
                logger.warning("%s_cleanup_failed error=%s", adapter.name, exc)
                continue
            for name, modified_at in files:
                if name in expected:
                    continue
                if modified_at is not None and modified_at > cutoff:
                    continue
                try:
                    adapter.delete(name)
                    removed.append(name)
                except Exception as exc:
                    logger.warning("%s_delete_failed file=%s error=%s", adapter.name, name, exc)
        return sorted(removed)
