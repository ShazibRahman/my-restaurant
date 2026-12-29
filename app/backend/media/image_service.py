"""Pure image validation, resizing, and image-reference naming."""

import io
import re
import threading

from PIL import Image, ImageOps

_IMAGE_NAME_RE = re.compile(r"[0-9a-f]{32}\.(?:jpg|png|gif|webp)")
_MANAGED_IMAGE_RE = re.compile(r"[0-9a-f]{32}(?:-thumb)?\.(?:jpg|png|gif|webp)")
THUMB_SUFFIX = "-thumb"
MAX_CONCURRENT_DECODES = 2
_DECODE_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_DECODES)


def is_valid_image_name(filename: str | None) -> bool:
    return isinstance(filename, str) and bool(_IMAGE_NAME_RE.fullmatch(filename))


def is_managed_image_name(filename: str | None) -> bool:
    return isinstance(filename, str) and bool(_MANAGED_IMAGE_RE.fullmatch(filename))


def thumb_name(filename: str) -> str:
    stem, dot, ext = filename.rpartition(".")
    return f"{stem}{THUMB_SUFFIX}.{ext}" if dot else filename


class ImageService:
    MAX_IMAGE_BYTES = 5 * 1024 * 1024
    MAX_IMAGE_PIXELS = 40_000_000
    CARD_SIZE = 480
    CARD_QUALITY = 80
    THUMB_SIZE = 160
    THUMB_QUALITY = 78

    @classmethod
    def validate_bytes(cls, data: bytes) -> str:
        if not isinstance(data, bytes):
            raise ValueError("Invalid image data.")
        if len(data) > cls.MAX_IMAGE_BYTES:
            raise ValueError("Image must be 5 MB or smaller.")
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
            return ".gif"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return ".webp"
        raise ValueError("Only JPG, PNG, GIF, or WebP images are allowed.")

    @staticmethod
    def _validate_specs(specs) -> list[tuple[int, int]]:
        validated = []
        for size, quality in specs:
            if isinstance(size, bool) or not isinstance(size, int) or not (1 <= size <= 2048):
                raise ValueError("Invalid image size.")
            if isinstance(quality, bool) or not isinstance(quality, int) or not (1 <= quality <= 95):
                raise ValueError("Invalid image quality.")
            validated.append((size, quality))
        if not validated:
            raise ValueError("No image sizes requested.")
        return validated

    @staticmethod
    def _to_rgb(image):
        if image.mode in ("RGBA", "LA") or (
            image.mode == "P" and "transparency" in image.info
        ):
            rgba = image.convert("RGBA")
            try:
                bands = rgba.split()
                try:
                    background = Image.new("RGB", rgba.size, (255, 255, 255))
                    background.paste(rgba, mask=bands[-1])
                    return background
                finally:
                    for band in bands:
                        band.close()
            finally:
                rgba.close()
        return image if image.mode == "RGB" else image.convert("RGB")

    @classmethod
    def _render_variants(cls, data: bytes, specs: list[tuple[int, int]]) -> list[bytes]:
        try:
            with Image.open(io.BytesIO(data)) as source:
                width, height = source.size
                if width <= 0 or height <= 0 or width * height > cls.MAX_IMAGE_PIXELS:
                    raise ValueError("Image dimensions are too large.")
                oriented = ImageOps.exif_transpose(source)
                try:
                    rgb = cls._to_rgb(oriented)
                    try:
                        rendered = []
                        for size, quality in specs:
                            resized = ImageOps.fit(
                                rgb,
                                (size, size),
                                method=Image.Resampling.LANCZOS,
                                centering=(0.5, 0.5),
                            )
                            try:
                                with io.BytesIO() as output:
                                    resized.save(
                                        output,
                                        format="JPEG",
                                        quality=quality,
                                        optimize=True,
                                        progressive=True,
                                    )
                                    rendered.append(output.getvalue())
                            finally:
                                resized.close()
                        return rendered
                    finally:
                        if rgb is not oriented:
                            rgb.close()
                finally:
                    if oriented is not source:
                        oriented.close()
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError("Invalid or corrupted image.") from exc

    @classmethod
    def render_square_jpeg_variants(cls, data: bytes, specs) -> list[bytes]:
        """Decode once, apply EXIF/mode normalization, and encode every requested size."""
        validated = cls._validate_specs(specs)
        cls.validate_bytes(data)
        with _DECODE_SLOTS:
            return cls._render_variants(data, validated)

    @classmethod
    def render_square_jpeg(cls, data: bytes, size: int, quality: int = 80) -> bytes:
        """Validate, decode, center-crop, strip metadata, and encode one JPEG."""
        return cls.render_square_jpeg_variants(data, [(size, quality)])[0]
