from dataclasses import dataclass


@dataclass(frozen=True)
class InlineImage:
    content_id: str
    data: bytes
    filename: str = "image.png"
    subtype: str = "png"
