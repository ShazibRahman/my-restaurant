import struct
import unittest

from app.backend.media import ReceiptPdfService, ReceiptStyle
from app.backend.media.receipt_pdf_service import PAGE_WIDTH
from app.backend.schemas import OrderLineOut, ReceiptOut, SettingsOut, TableReceiptOut

SETTINGS = SettingsOut(currency_code="INR", currency_symbol="₹", public_base_url="")


class ReceiptPdfTests(unittest.TestCase):
    def test_order_pdf_is_valid_thermal_pdf_and_supports_rupee_and_long_names(self):
        receipt = ReceiptOut(
            order_id=12, table_name="Table 1", status="placed", created_at=1798000000,
            lines=[
                OrderLineOut(item_id=1, name="Extra Long Signature Dum Biryani With Saffron and Burnt Onion", unit_price_cents=129900, qty=2, line_total_cents=259800),
                OrderLineOut(item_id=2, name="Coke", unit_price_cents=4000, qty=1, line_total_cents=4000),
            ],
            total_cents=263800,
        )
        pdf = ReceiptPdfService.order_pdf(receipt, SETTINGS)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertIn(b"%%EOF", pdf[-64:])
        self.assertGreater(len(pdf), 1000)
        # page width 80mm thermal
        self.assertGreater(PAGE_WIDTH, 200)
        self.assertLess(PAGE_WIDTH, 230)

    def test_table_pdf_merges_orders(self):
        lines = [OrderLineOut(item_id=1, name="Paneer Tikka", unit_price_cents=23000, qty=1, line_total_cents=23000)]
        orders = [
            ReceiptOut(order_id=1, table_name="Table 1", status="placed", created_at=1798000000, lines=lines, total_cents=23000),
            ReceiptOut(order_id=2, table_name="Table 1", status="served", created_at=1798000060, lines=lines, total_cents=23000),
        ]
        receipt = TableReceiptOut(table_name="Table 1", generation=2, generated_at=1798000100, orders=orders, total_cents=46000)
        pdf = ReceiptPdfService.table_pdf(receipt, SETTINGS)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertIn(b"%%EOF", pdf[-64:])
        self.assertGreater(len(pdf), 1000)

    def test_safe_filename_and_fallback_currency(self):
        from app.web.dependencies import safe_filename_part
        self.assertEqual(safe_filename_part('Table 1"\nmalicious/../x'), "Table-1-malicious-..-x")
        self.assertEqual(safe_filename_part("   ", "table"), "table")
        fallback = ReceiptStyle(regular="Helvetica", bold="Helvetica-Bold", rupee_supported=False)
        self.assertEqual(fallback.money(1250, "₹"), "Rs. 12.50")
        receipt = ReceiptOut(
            order_id=7, table_name="Table 1", status="placed", created_at=1798000000,
            lines=[OrderLineOut(item_id=1, name="Tea", unit_price_cents=2500, qty=1, line_total_cents=2500)],
            total_cents=2500,
        )
        pdf = ReceiptPdfService.order_pdf(receipt, SETTINGS, style=fallback)
        self.assertTrue(pdf.startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
