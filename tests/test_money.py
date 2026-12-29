import unittest

from app.backend.money import format_money


class MoneyFormatTests(unittest.TestCase):
    def test_formats_integer_minor_units_with_optional_symbol(self):
        self.assertEqual(format_money(1250), "12.50")
        self.assertEqual(format_money(1250, "₹"), "₹12.50")
        self.assertEqual(format_money(0, "$"), "$0.00")
        self.assertEqual(format_money(5, ""), "0.05")


if __name__ == "__main__":
    unittest.main()
