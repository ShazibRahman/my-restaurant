"""PDF receipt HTTP responses."""

import re

from fastapi.responses import Response


def safe_filename_part(value: str, fallback: str = "table") -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value or "").strip("-.")
    return slug[:60] or fallback


def pdf_response(content: bytes, filename: str, *, inline: bool = False):
    disposition = "inline" if inline else "attachment"
    return Response(
        content=content,
        media_type="application/pdf",
        headers={"Content-Disposition": f'{disposition}; filename="{filename}"'},
    )


def order_receipt_pdf_response(receipt, settings, *, inline: bool = False, timezone=None):
    from ..backend.media import ReceiptPdfService

    return pdf_response(
        ReceiptPdfService.order_pdf(receipt, settings, timezone=timezone),
        f"receipt-order-{receipt.order_id}.pdf",
        inline=inline,
    )


def table_receipt_pdf_response(receipt, settings, *, inline: bool = False, timezone=None):
    from ..backend.media import ReceiptPdfService

    return pdf_response(
        ReceiptPdfService.table_pdf(receipt, settings, timezone=timezone),
        f"table-receipt-{safe_filename_part(receipt.table_name)}-sitting-{receipt.generation}.pdf",
        inline=inline,
    )
