"""Immutable receipt styling resolved once per PDF render."""

from dataclasses import dataclass

from ..money import format_money


@dataclass(frozen=True)
class ReceiptStyle:
    regular: str
    bold: str
    rupee_supported: bool

    def money(self, cents: int, symbol: str) -> str:
        text = format_money(cents, symbol)
        if not self.rupee_supported:
            text = text.replace("₹", "Rs. ")
        return text
