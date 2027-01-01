import unittest

from pydantic import ValidationError as PydanticValidationError

from app.backend.schemas import (
    AnalyticsDayOut,
    CartOrderIn,
    CategoryIn,
    CustomerOrderOut,
    ForgotPasswordIn,
    ItemIn,
    ItemsUpdateIn,
    MenuCategoryOut,
    MenuItemOut,
    OrderLineOut,
    PasswordResetIn,
    ReceiptOut,
    SettingsIn,
    StatusIn,
    TableIn,
)


class SchemaTests(unittest.TestCase):
    def test_category_in_has_no_beverage_flag_and_validates_name(self):
        self.assertNotIn("is_beverage", CategoryIn.model_fields)
        self.assertNotIn("is_beverage", MenuCategoryOut.model_fields)
        c = CategoryIn(name="  Mocktails  ", sort_order="3", is_active=True)
        self.assertEqual(c.name, "Mocktails")
        self.assertEqual(c.sort_order, 3)
        self.assertTrue(c.is_active)
        for bad_name in ("", "   ", "x" * 101):
            with self.assertRaises(PydanticValidationError):
                CategoryIn(name=bad_name)
        with self.assertRaises(PydanticValidationError):
            CategoryIn(name="A", sort_order=10**12)

    def test_item_in_price_parsing_and_strict_bounds(self):
        item = ItemIn(category_id=1, name=" Coke ", description="", price="19.99", is_veg=True, is_available=True)
        self.assertEqual(item.name, "Coke")
        self.assertEqual(item.price_cents, 1999)
        direct = ItemIn(category_id=2, name="Tea", price_cents=5000)
        self.assertEqual(direct.price_cents, 5000)
        self.assertFalse(direct.is_veg)
        self.assertTrue(direct.is_available)

        for bad in (
            dict(price="NaN"), dict(price="Infinity"), dict(price="-5"), dict(price="1.999"),
            dict(price="abc"), dict(price_cents=True), dict(price_cents=-1), dict(price_cents=10_000_001),
            dict(description="x" * 501), dict(category_id=True), dict(category_id=0), dict(name=""),
        ):
            kw = dict(category_id=1, name="X", price="10.00")
            kw.update(bad)
            with self.subTest(kw=kw), self.assertRaises(PydanticValidationError):
                ItemIn(**kw)

    def test_cart_order_in_from_json_or_dict(self):
        self.assertEqual(CartOrderIn(items='{"4": 2, "5": 1}').items, {4: 2, 5: 1})
        self.assertEqual(CartOrderIn(items={4: 2}).items, {4: 2})
        for bad in ("not json", "[]", "null", {}, {4: 0}, {4: 21}, {4: True}, {4: 2.5}, {4: "2"}, {10**30: 1}, {-2: 1}):
            with self.subTest(bad=bad), self.assertRaises(PydanticValidationError):
                CartOrderIn(items=bad)

    def test_cart_order_in_request_id(self):
        self.assertIsNone(CartOrderIn(items={1: 1}).request_id)
        self.assertIsNone(CartOrderIn(items={1: 1}, request_id=None).request_id)
        self.assertIsNone(CartOrderIn(items={1: 1}, request_id="").request_id)
        valid_uuid = "123e4567-e89b-12d3-a456-426614174000"
        valid_hex = "a1" * 16
        self.assertEqual(CartOrderIn(items={1: 1}, request_id=f"  {valid_uuid}  ").request_id, valid_uuid)
        self.assertEqual(CartOrderIn(items={1: 1}, request_id=valid_hex).request_id, valid_hex)
        for bad in ("short", "a" * 15, "a" * 65, "bad request id!!", "a" * 16 + "!", "   ", 1234567890123456, ["a" * 16]):
            with self.subTest(bad=bad), self.assertRaises(PydanticValidationError):
                CartOrderIn(items={1: 1}, request_id=bad)

    def test_items_update_dto_from_form_prefix(self):
        a = ItemsUpdateIn(items={"item_7": "3", "item_8": "", "submit": "Save"})
        self.assertEqual(a.items, {7: 3, 8: 0})
        self.assertEqual(ItemsUpdateIn(items={}).items, {})
        for bad in ({"item_abc": "2"}, {"item_10": "xyz"}, {"item_10": "21"}, {"item_10": "-1"}, "bad"):
            with self.subTest(bad=bad), self.assertRaises(PydanticValidationError):
                ItemsUpdateIn(items=bad)

    def test_settings_in_defaults_inr_and_validates(self):
        s = SettingsIn()
        self.assertEqual((s.currency_code, s.currency_symbol), ("INR", "₹"))
        s2 = SettingsIn(currency_code=" usd ", currency_symbol=" $ ")
        self.assertEqual((s2.currency_code, s2.currency_symbol), ("USD", "$"))
        for bad in (
            dict(currency_code=""), dict(currency_code="ABCD"), dict(currency_code="US1"),
            dict(currency_symbol=""), dict(currency_symbol="x" * 5),
        ):
            with self.subTest(bad=bad), self.assertRaises(PydanticValidationError):
                SettingsIn(**bad)

    def test_forgot_and_reset_password_in(self):
        self.assertEqual(ForgotPasswordIn(email=" Owner@Example.com ").email, "owner@example.com")
        for bad in ("", "not-an-email", "a@b", "x" * 250 + "@example.com"):
            with self.subTest(bad=bad), self.assertRaises(PydanticValidationError):
                ForgotPasswordIn(email=bad)
        valid = PasswordResetIn(new_password="newpass123", confirm_password="newpass123")
        self.assertEqual(valid.new_password, "newpass123")
        for kwargs in (
            dict(new_password="short", confirm_password="short"),
            dict(new_password="newpass123", confirm_password="otherpass1"),
            dict(new_password="x" * 129, confirm_password="x" * 129),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(PydanticValidationError):
                PasswordResetIn(**kwargs)

    def test_table_and_status_in(self):
        self.assertEqual(TableIn(name="  Table 7 ").name, "Table 7")
        with self.assertRaises(PydanticValidationError):
            TableIn(name=" ")
        for s in ("placed", "preparing", "served", "cancelled"):
            self.assertEqual(StatusIn(status=s).status, s)
        for bad in ("cooked", "", None):
            with self.assertRaises(PydanticValidationError):
                StatusIn(status=bad)

    def test_output_dto_shapes(self):
        cat = MenuCategoryOut(
            id=1, name="Main Dish", sort_order=0, is_active=True,
            items=[MenuItemOut(id=2, category_id=1, name="Idli", description="", price_cents=5000,
                               is_veg=True, image_file=None, is_available=True)],
        )
        self.assertIsInstance(cat.items, list)
        self.assertEqual(cat.items[0].name, "Idli")
        self.assertNotIn("is_beverage", cat.model_dump())

        line = OrderLineOut(item_id=2, name="Idli", unit_price_cents=5000, qty=2, line_total_cents=10000)
        self.assertNotIn("is_beverage", line.model_dump())
        order = CustomerOrderOut(
            id=9, status="placed", total_cents=10000, version=1, created_at=1000, is_owner=True,
            can_edit_order=True, editable_seconds_remaining=42, lines=[line],
        )
        dumped = order.model_dump()
        self.assertEqual(dumped["editable_seconds_remaining"], 42)
        self.assertIsNone(CustomerOrderOut(
            id=10, status="cancelled", total_cents=10000, version=1, created_at=1000,
            is_owner=True, can_edit_order=False, lines=[line],
        ).editable_seconds_remaining)
        self.assertNotIn("session_id", dumped)
        self.assertNotIn("can_edit_drinks", dumped)
        self.assertNotIn("drink_choices", dumped)

        day = AnalyticsDayOut(
            day=1, date_iso="2027-01-01",
            date_label="Friday, 01 January 2027", earnings_cents=1000, orders_count=1,
            is_selected=True, is_today=False,
        )
        self.assertEqual(day.date_label, "Friday, 01 January 2027")

        receipt = ReceiptOut(order_id=9, table_name="Table 1", status="placed", created_at=1000,
                             lines=[line], total_cents=10000)
        self.assertEqual(receipt.order_id, 9)


if __name__ == "__main__":
    unittest.main()
