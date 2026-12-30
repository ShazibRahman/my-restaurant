"""80 mm thermal receipt PDF renderer (ReportLab, bundled Roboto font with ₹ glyph)."""

import io
import threading
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from ..config.timezone import DEFAULT_RESTAURANT_TIMEZONE

from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from .receipt_style import ReceiptStyle

PAGE_WIDTH = 80 * mm
MARGIN_X = 4 * mm
MARGIN_TOP = 5 * mm
MARGIN_BOTTOM = 6 * mm
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN_X
_FONT_DIR = Path(__file__).resolve().parent / "fonts"
_REGULAR = "ReceiptSans"
_BOLD = "ReceiptSans-Bold"
_font_lock = threading.Lock()


@lru_cache(maxsize=1)
def _default_style() -> ReceiptStyle:
    with _font_lock:
        try:
            if _REGULAR not in pdfmetrics.getRegisteredFontNames():
                pdfmetrics.registerFont(TTFont(_REGULAR, str(_FONT_DIR / "Receipt-Regular.ttf")))
                pdfmetrics.registerFont(TTFont(_BOLD, str(_FONT_DIR / "Receipt-Bold.ttf")))
                pdfmetrics.registerFontFamily(
                    _REGULAR, normal=_REGULAR, bold=_BOLD, italic=_REGULAR, boldItalic=_BOLD
                )
            return ReceiptStyle(regular=_REGULAR, bold=_BOLD, rupee_supported=True)
        except Exception:
            return ReceiptStyle(regular="Helvetica", bold="Helvetica-Bold", rupee_supported=False)


def _wrap(text: str, font: str, size: float, max_width: float) -> list[str]:
    text = " ".join(str(text).split())
    if not text:
        return [""]
    words = text.split(" ")
    lines: list[str] = []
    current = ""
    for word in words:
        candidate = f"{current} {word}".strip()
        if pdfmetrics.stringWidth(candidate, font, size) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
            current = ""
        while pdfmetrics.stringWidth(word, font, size) > max_width and len(word) > 1:
            lo, hi = 1, len(word)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if pdfmetrics.stringWidth(word[:mid], font, size) <= max_width:
                    lo = mid
                else:
                    hi = mid - 1
            cut = max(1, lo)
            lines.append(word[:cut])
            word = word[cut:]
        current = word
    if current:
        lines.append(current)
    return lines or [""]


def _line_blocks(lines, sym: str, style: ReceiptStyle) -> list[dict]:
    blocks: list[dict] = []
    for line in lines:
        blocks.append({
            "kind": "row", "left": f"{line.qty} x {line.name}",
            "right": style.money(line.line_total_cents, sym), "font": style.regular, "size": 8.5,
        })
        blocks.append({
            "kind": "text", "text": f"   {style.money(line.unit_price_cents, sym)} each",
            "font": style.regular, "size": 7.5, "align": "left", "after": 2,
        })
    return blocks


class ReceiptPdfService:
    @classmethod
    def order_pdf(cls, receipt, settings, *, style: ReceiptStyle | None = None,
                  timezone: ZoneInfo | None = None) -> bytes:
        style = style or _default_style()
        tz = timezone or ZoneInfo(DEFAULT_RESTAURANT_TIMEZONE)
        sym = settings.currency_symbol
        blocks: list[dict] = []
        blocks.append({"kind": "text", "text": "MY RESTAURANT", "font": style.bold, "size": 12, "align": "center", "after": 1})
        blocks.append({"kind": "text", "text": "Order receipt", "font": style.regular, "size": 9, "align": "center", "after": 2})
        when = datetime.fromtimestamp(receipt.created_at, tz).strftime("%Y-%m-%d %H:%M")
        blocks.append({"kind": "kv", "label": "Table", "value": receipt.table_name, "size": 8.5})
        blocks.append({"kind": "kv", "label": "Order", "value": f"#{receipt.order_id}", "size": 8.5})
        blocks.append({"kind": "kv", "label": "Time", "value": when, "size": 8.5})
        blocks.append({"kind": "rule"})
        blocks.extend(_line_blocks(receipt.lines, sym, style))
        blocks.append({"kind": "rule"})
        blocks.append({
            "kind": "row", "left": "TOTAL", "right": style.money(receipt.total_cents, sym),
            "font": style.bold, "size": 10.5, "extra": 2,
        })
        blocks.append({
            "kind": "text", "text": f"All amounts in {settings.currency_code}.", "font": style.regular,
            "size": 7.5, "align": "center", "after": 1,
        })
        blocks.append({
            "kind": "text", "text": "Thank you — please come again.", "font": style.regular,
            "size": 8.5, "align": "center", "after": 0,
        })
        return cls._render(blocks, style=style, title=f"Receipt order #{receipt.order_id}")

    @classmethod
    def table_pdf(cls, receipt, settings, *, style: ReceiptStyle | None = None,
                  timezone: ZoneInfo | None = None) -> bytes:
        style = style or _default_style()
        tz = timezone or ZoneInfo(DEFAULT_RESTAURANT_TIMEZONE)
        sym = settings.currency_symbol
        blocks: list[dict] = []
        blocks.append({"kind": "text", "text": "MY RESTAURANT", "font": style.bold, "size": 12, "align": "center", "after": 1})
        blocks.append({"kind": "text", "text": "Table receipt", "font": style.regular, "size": 9, "align": "center", "after": 2})
        when = datetime.fromtimestamp(receipt.generated_at, tz).strftime("%Y-%m-%d %H:%M")
        blocks.append({"kind": "kv", "label": "Table", "value": receipt.table_name, "size": 8.5})
        blocks.append({"kind": "kv", "label": "Sitting", "value": f"#{receipt.generation}", "size": 8.5})
        blocks.append({"kind": "kv", "label": "Printed", "value": when, "size": 8.5})
        for order in receipt.orders:
            blocks.append({"kind": "rule"})
            ordered = datetime.fromtimestamp(order.created_at, tz).strftime("%Y-%m-%d %H:%M")
            blocks.append({
                "kind": "text", "text": f"Order #{order.order_id} ({ordered})",
                "font": style.bold, "size": 8.5, "align": "left", "after": 1,
            })
            blocks.extend(_line_blocks(order.lines, sym, style))
            blocks.append({
                "kind": "row", "left": "Subtotal", "right": style.money(order.total_cents, sym),
                "font": style.regular, "size": 8.5, "extra": 2,
            })
        blocks.append({"kind": "rule"})
        blocks.append({
            "kind": "row", "left": "TOTAL TABLE BILL", "right": style.money(receipt.total_cents, sym),
            "font": style.bold, "size": 10.5, "extra": 2,
        })
        blocks.append({
            "kind": "text", "text": f"Cancelled orders excluded. All amounts in {settings.currency_code}.",
            "font": style.regular, "size": 7.5, "align": "center", "after": 1,
        })
        blocks.append({
            "kind": "text", "text": "Thank you — please come again.", "font": style.regular,
            "size": 8.5, "align": "center", "after": 0,
        })
        return cls._render(blocks, style=style, title=f"Table receipt {receipt.table_name}")

    @classmethod
    def _render(cls, blocks: list[dict], *, style: ReceiptStyle, title: str) -> bytes:
        prepared: list[tuple[dict, list[str] | None]] = []
        for block in blocks:
            if block["kind"] == "kv":
                block = {
                    "kind": "text", "text": f"{block['label']}: {block['value']}",
                    "font": style.regular, "size": block["size"], "align": "left", "after": 0,
                }
            lines = None
            if block["kind"] == "row":
                size = block["size"]
                font = block["font"]
                right_w = pdfmetrics.stringWidth(block["right"], font, size)
                lines = _wrap(block["left"], font, size, max(40, CONTENT_WIDTH - right_w - 5))
            elif block["kind"] == "text":
                lines = _wrap(block["text"], block["font"], block["size"], CONTENT_WIDTH)
            prepared.append((block, lines))

        def draw(pdf, start_y: float) -> float:
            y = start_y
            for block, lines in prepared:
                kind = block["kind"]
                if kind == "rule":
                    y -= 4.5
                    if pdf is not None:
                        pdf.saveState()
                        pdf.setDash(2, 2)
                        pdf.setLineWidth(0.5)
                        pdf.line(MARGIN_X, y, PAGE_WIDTH - MARGIN_X, y)
                        pdf.restoreState()
                    y -= 4.5
                elif kind == "row":
                    size = block["size"]
                    font = block["font"]
                    for line in lines or []:
                        y -= size * 1.35
                        if pdf is not None:
                            pdf.setFont(font, size)
                            pdf.drawString(MARGIN_X, y, line)
                    if pdf is not None:
                        pdf.setFont(font, size)
                        pdf.drawRightString(PAGE_WIDTH - MARGIN_X, y, block["right"])
                    y -= block.get("extra", 0) + 1.5
                else:
                    size = block["size"]
                    font = block["font"]
                    align = block.get("align", "left")
                    for line in lines or []:
                        y -= size * 1.35
                        if pdf is not None:
                            pdf.setFont(font, size)
                            if align == "center":
                                pdf.drawCentredString(PAGE_WIDTH / 2, y, line)
                            elif align == "right":
                                pdf.drawRightString(PAGE_WIDTH - MARGIN_X, y, line)
                            else:
                                pdf.drawString(MARGIN_X, y, line)
                    y -= block.get("after", 0) + 1
            return y

        used_height = -draw(None, 0.0)
        page_height = max(MARGIN_TOP + used_height + MARGIN_BOTTOM, 100 * mm)
        buffer = io.BytesIO()
        pdf = canvas.Canvas(buffer, pagesize=(PAGE_WIDTH, page_height), pageCompression=1)
        pdf.setTitle(title)
        pdf.setAuthor("My Restaurant")
        draw(pdf, page_height - MARGIN_TOP)
        pdf.showPage()
        pdf.save()
        return buffer.getvalue()
