from typing import Protocol

from .email_image import InlineImage


class EmailSender(Protocol):
    def send(
        self,
        to: str,
        subject: str,
        text: str,
        html: str | None = None,
        inline_images: list[InlineImage] | None = None,
    ) -> None: ...
