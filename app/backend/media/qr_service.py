import qrcode
from qrcode.image.svg import SvgPathImage


class QrService:
    @staticmethod
    def svg(url: str) -> str:
        image = qrcode.make(url, image_factory=SvgPathImage, box_size=10, border=2)
        result = image.to_string(encoding="unicode")
        return result.decode("utf-8") if isinstance(result, bytes) else result
