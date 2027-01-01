import io
import json
import os
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote_plus

from fastapi.testclient import TestClient
from PIL import Image

import tests.helpers as helpers


def _make_png():
    buf = io.BytesIO()
    Image.new("RGB", (120, 80), (180, 90, 40)).save(buf, format="PNG")
    return buf.getvalue()


PNG_BYTES = _make_png()
STATIC_DIR = Path(__file__).resolve().parent.parent / "app" / "web" / "static"


class HttpBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app, self.root = helpers.make_app(self.tmp.name)
        self.ids = helpers.seed_menu_and_table(self.app)
        self._clients = []

    def tearDown(self):
        for c in self._clients:
            c.close()
        self.app.state.database.dispose()
        self.tmp.cleanup()

    def client(self) -> TestClient:
        c = helpers.test_client(self.app)
        self._clients.append(c)
        return c

    def admin(self) -> TestClient:
        c = self.client()
        helpers.login_admin(c)
        return c

    def scan(self) -> TestClient:
        c = self.client()
        helpers.scan_table(c, self.ids["qr_token"])
        return c


class CustomerAppTests(HttpBase):
    def test_qr_scan_cookie_and_menu_render(self):
        from app.backend.config import MAX_REQUEST_BODY_BYTES
        with self.assertLogs("restaurant", level="WARNING") as logs:
            oversized = self.client().post(
                "/admin/orders", content=b"",
                headers={"Content-Length": str(MAX_REQUEST_BODY_BYTES + 1)},
            )
        self.assertEqual(oversized.status_code, 413)
        output = "\n".join(logs.output)
        self.assertIn("request_too_large", output)
        self.assertIn("method=POST path='<admin>/orders'", output)
        self.assertNotIn("/admin/", output)

        fresh = self.client()
        r = fresh.get("/", follow_redirects=False)
        self.assertEqual(r.status_code, 200)
        self.assertIn("QR", r.text)
        r = fresh.get("/menu", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/")
        r = fresh.post("/orders", data={"cart": "{}"}, follow_redirects=False)
        self.assertEqual(r.status_code, 403)
        r = fresh.get("/t/not-a-token", follow_redirects=False)
        self.assertEqual(r.status_code, 404)

        alice = self.client()
        r = alice.get(f"/t/{self.ids['qr_token']}", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        set_cookie = r.headers["set-cookie"].lower()
        self.assertIn("httponly", set_cookie)
        self.assertIn("samesite=lax", set_cookie)

        r = alice.get("/menu")
        self.assertEqual(r.status_code, 200)
        for text in ("Biryani", "Coke", "Paneer Tikka", "VEG", "NON-VEG", "250.00", "₹", 'id="veg-only"', "dish-grid compact", 'class="cat-nav"'):
            self.assertIn(text, r.text)
        self.assertNotIn("Fresh Lime Soda", r.text)
        self.assertIn(f'data-cart-key="cart:{self.ids["table_id"]}:1"', r.text)
        r = alice.get("/", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/menu")

    def test_common_bot_paths_return_success(self):
        c = self.client()
        favicon = c.get("/favicon.ico", follow_redirects=False)
        self.assertEqual(favicon.status_code, 307)
        self.assertEqual(favicon.headers["location"], "/static/favicon.svg")
        robots = c.get("/robots.txt")
        self.assertEqual(robots.status_code, 200)
        self.assertIn("Disallow: /t/", robots.text)
        sitemap = c.get("/sitemap.xml")
        self.assertEqual(sitemap.status_code, 200)
        self.assertIn("application/xml", sitemap.headers["content-type"])
        self.assertIn("<loc>http://testserver/</loc>", sitemap.text)

    def test_menu_js_rotates_request_id_on_submitted_conflict(self):
        r = self.client().get("/static/menu.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("already submitted", r.text)

    def test_menu_js_bfcache_unlocks_and_respects_view_only(self):
        js = (STATIC_DIR / "menu.js").read_text()
        self.assertIn("form.dataset.canOrder", js)
        self.assertIn("if (!canOrder)", js)
        self.assertIn("placeBtn.dataset.locked = ''", js)
        self.assertIn("placeBtn.textContent = 'Place order'", js)
        self.assertIn("event.persisted", js)

    def test_ui_mobile_targets_overlay_and_disabled_states(self):
        css = helpers.read_static_css()
        for snippet in (
            "min-height: 44px",
            "body.sidebar-open .toast-stack { display: none; }",
            ".toast-stack { position: fixed; top: 70px; right: 22px; z-index: 54;",
            ".orders-link.is-disabled:hover",
            "border-color: var(--line-strong)",
            ".mobile-menu-btn { width: 44px; height: 44px; flex: 0 0 44px; }",
            ".notif-bell { width: 44px; height: 44px; background: var(--paper); }",
            ".btn-sm { min-height: 44px; min-width: 44px; }",
        ):
            self.assertIn(snippet, css)

    def test_cancelled_order_shows_explanation_and_no_charge(self):
        alice = self.scan()
        cart = json.dumps({str(self.ids["biryani"]): 1})
        self.assertEqual(alice.post("/orders", data={"cart": cart}, follow_redirects=False).status_code, 303)
        with self.app.state.database.new_session() as session:
            from app.backend.services import OrderService
            OrderService(session).set_status(1, "cancelled")
        page = alice.get("/orders").text
        self.assertIn("cancelled and is not billed", page)
        self.assertIn("Cancelled — not billed", page)
        self.assertIn("was ₹250.00", page)
        self.assertNotIn("Order total (cancelled — not billed)", page)
        self.assertNotIn('href="/orders/1/receipt"', page)
        self.assertIn("₹0.00", page)
        sara = self.scan()
        other_page = sara.get("/orders").text
        self.assertIn("cancelled and is not billed", other_page)
        self.assertNotIn('href="/orders/1/receipt"', other_page)
        self.assertNotIn("Placed by another phone", other_page)

    def test_customer_order_edit_countdown_and_lock_controls(self):
        alice = self.scan()
        cart = json.dumps({str(self.ids["biryani"]): 1})
        alice.post("/orders", data={"cart": cart}, follow_redirects=False)
        page = alice.get("/orders").text
        self.assertIn("data-edit-countdown", page)
        self.assertIn('data-seconds="', page)
        self.assertIn("data-edit-locked-message", page)
        self.assertNotIn('role="Timer"', page)
        js = (STATIC_DIR / "orders.js").read_text()
        for snippet in ("lockControls", "data-edit-countdown", "control.disabled = true", "lockedMessage"):
            self.assertIn(snippet, js)

    def test_custom_confirm_dialog_replaces_browser_confirm(self):
        alice = self.scan()
        cart = {str(self.ids["biryani"]): 1}
        alice.post("/orders", data={"cart": json.dumps(cart)}, follow_redirects=False)
        html = alice.get("/orders").text
        self.assertIn('id="confirm-dialog"', html)
        self.assertIn('src="/static/confirm.js"', html)
        self.assertIn('data-confirm="Remove Biryani from this order?"', html)
        self.assertNotIn("window.confirm", html)
        js = self.client().get("/static/confirm.js")
        self.assertEqual(js.status_code, 200)
        self.assertIn("showModal", js.text)
        self.assertIn("requestSubmit", js.text)
        self.assertNotIn("window.confirm", js.text)

    def test_order_version_hidden_and_stale_customer_form_rejected(self):
        alice = self.scan()
        cart = {str(self.ids["biryani"]): 1, str(self.ids["coke"]): 1}
        alice.post("/orders", data={"cart": json.dumps(cart)}, follow_redirects=False)
        page = alice.get("/orders").text
        self.assertIn('<input type="hidden" name="version" value="1">', page)
        r = alice.post("/orders/1/items", data={f"item_{self.ids['coke']}": "2", "version": "1"},
                       follow_redirects=False)
        self.assertEqual(r.headers["location"], "/orders?ok=Order+updated.")
        self.assertIn('<input type="hidden" name="version" value="2">', alice.get("/orders").text)
        r = alice.post("/orders/1/items", data={f"item_{self.ids['coke']}": "5", "version": "1"},
                       follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("changed in another window", unquote_plus(r.headers["location"]))
        r = alice.post(f"/orders/1/items/{self.ids['coke']}/delete", data={"version": "1"},
                       follow_redirects=False)
        self.assertIn("changed in another window", unquote_plus(r.headers["location"]))
        self.assertIn('<input type="hidden" name="version" value="2">', alice.get("/orders").text)
        r = alice.post(f"/orders/1/items/{self.ids['coke']}/delete", data={"version": "2"},
                       follow_redirects=False)
        self.assertEqual(r.headers["location"], "/orders?ok=Item+removed.")
        self.assertIn('<input type="hidden" name="version" value="3">', alice.get("/orders").text)

    def test_order_request_id_menu_and_replay(self):
        from app.backend.security import RateLimitPolicy
        self.app.state.rate_limit_config.order_place_session = RateLimitPolicy("order_place_session", 100, 60)
        self.app.state.rate_limit_config.order_place_table = RateLimitPolicy("order_place_table", 100, 60)
        alice = self.scan()
        table_id = self.ids["table_id"]
        request_key = f"order-request:{table_id}:1"
        menu_html = alice.get("/menu").text
        self.assertIn(f'data-request-key="{request_key}"', menu_html)
        self.assertIn('name="request_id" id="order-request-id"', menu_html)

        rid = "e" * 32
        cart = json.dumps({str(self.ids["coke"]): 1})
        r1 = alice.post("/orders", data={"cart": cart, "request_id": rid}, follow_redirects=False)
        self.assertEqual(r1.status_code, 303)
        self.assertEqual(r1.headers["location"], "/orders?placed=1")

        orders_html = alice.get("/orders?placed=1").text
        self.assertIn(f'data-request-key="{request_key}"', orders_html)
        self.assertIn('<script src="/static/orders.js"></script>', orders_html)
        self.assertIn("localStorage.removeItem(root.dataset.requestKey)", (STATIC_DIR / "orders.js").read_text())

        r2 = alice.post("/orders", data={"cart": cart, "request_id": rid}, follow_redirects=False)
        self.assertEqual(r2.status_code, 303)
        self.assertEqual(r2.headers["location"], "/orders?placed=1")
        with self.app.state.database.new_session() as s:
            from app.backend.services import AdminBoardService
            active = AdminBoardService(s).page(1).active_orders
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0].total_cents, 4000)

        different_cart = json.dumps({str(self.ids["biryani"]): 1})
        r = alice.post("/orders", data={"cart": different_cart, "request_id": rid}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/menu?"))
        self.assertIn("already+submitted", r.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import AdminBoardService
            self.assertEqual(len(AdminBoardService(s).page(1).active_orders), 1)

        bob = self.scan()
        r = bob.post("/orders", data={"cart": cart, "request_id": rid}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/menu?"))
        self.assertIn("already+submitted", r.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import AdminBoardService
            active = AdminBoardService(s).page(1).active_orders
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0].total_cents, 4000)

        r = alice.post("/orders", data={"cart": cart, "request_id": "short"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=Invalid+order+request", r.headers["location"])
        self.assertTrue(r.headers["location"].startswith("/menu?"))

    def test_place_order_and_non_orderer_rules_over_http(self):
        alice = self.scan()
        fresh_menu = alice.get("/menu").text
        self.assertIn("No orders yet at this table", fresh_menu)
        self.assertNotIn('href="/orders"', fresh_menu)
        r = alice.get("/orders", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/menu?info=", r.headers["location"])
        self.assertIn("No orders yet for this table", unquote_plus(r.headers["location"]))
        self.assertIn("No orders yet for this table", alice.get("/orders").text)
        cart = {str(self.ids["biryani"]): 2, str(self.ids["coke"]): 1}
        r = alice.post("/orders", data={"cart": json.dumps(cart)}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/orders?placed=1")
        placed_html = alice.get("/orders?placed=1").text
        self.assertIn('<script src="/static/orders.js"></script>', placed_html)
        self.assertIn('history.replaceState(null, "", "/orders")', (STATIC_DIR / "orders.js").read_text())

        r = alice.get("/orders")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Biryani", r.text)
        self.assertIn("Order #1", r.text)
        self.assertIn(f'name="item_{self.ids["coke"]}"', r.text)
        self.assertIn(f'name="item_{self.ids["biryani"]}"', r.text)
        self.assertIn("Change this order", r.text)
        self.assertIn("one minute", r.text)
        self.assertIn("250.00 each", r.text)
        self.assertIn("540.00", r.text)
        self.assertIn("Save changes", r.text)
        self.assertIn('<a class="orders-link" href="/orders" data-orders-link>', alice.get("/menu").text)

        sara = self.scan()
        sara_menu = sara.get("/menu").text
        self.assertIn('data-can-order="false"', sara_menu)
        self.assertIn('data-inc aria-label="Add one Biryani" disabled', sara_menu)
        self.assertIn('data-dec aria-label="Remove one Biryani" disabled', sara_menu)
        self.assertIn("View-only", sara_menu)
        r = sara.get("/orders")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Biryani", r.text)
        self.assertIn("Placed by another phone", r.text)
        self.assertIn("You can only see this table", r.text)
        self.assertNotIn("Change this order", r.text)
        self.assertNotIn(f'action="/orders/1/items"', r.text)
        r = sara.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False)
        self.assertEqual(r.status_code, 403)
        r = sara.post("/orders/1/items", data={f"item_{self.ids['coke']}": "5"}, follow_redirects=False)
        self.assertEqual(r.status_code, 403)
        self.assertIn("Only the phone that placed this order can change it", r.text)
        self.assertIn("counter", r.text)
        r = sara.post(f"/orders/1/items/{self.ids['coke']}/delete", follow_redirects=False)
        self.assertEqual(r.status_code, 403)

        r = alice.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        r = alice.get("/orders")
        self.assertIn("Order #1", r.text)
        self.assertIn("Order #2", r.text)

    def test_rotate_qr_revokes_existing_customer_cookies(self):
        alice = self.scan()
        cart = json.dumps({str(self.ids["coke"]): 1})
        self.assertEqual(alice.post("/orders", data={"cart": cart}, follow_redirects=False).status_code, 303)
        admin = self.admin()
        r = admin.post(
            f"/admin/tables/{self.ids['table_id']}/rotate-qr", follow_redirects=False,
        )
        self.assertEqual(r.status_code, 303)
        blocked_menu = alice.get("/menu", follow_redirects=False)
        self.assertEqual(blocked_menu.status_code, 403)
        self.assertIn("QR code changed", blocked_menu.text)
        self.assertIn("scan the current QR code", blocked_menu.text)
        self.assertNotIn("sitting has ended", blocked_menu.text.lower())
        self.assertEqual(alice.get("/orders", follow_redirects=False).status_code, 403)
        self.assertEqual(alice.post("/orders", data={"cart": cart}, follow_redirects=False).status_code, 403)

        from app.backend.services import TableService
        with self.app.state.database.new_session() as db_s:
            table = TableService(db_s).get_current(self.ids["table_id"], 1)
        self.assertIsNotNone(table)
        self.assertNotEqual(table.qr_token, self.ids["qr_token"])
        self.assertEqual(self.client().get(f"/t/{self.ids['qr_token']}", follow_redirects=False).status_code, 404)
        # Rescanning with the same phone/session restores access to the same sitting/orders.
        helpers.scan_table(alice, table.qr_token)
        self.assertEqual(alice.get("/menu").status_code, 200)
        self.assertIn("Biryani", alice.get("/menu").text)
        self.assertIn("Order #1", alice.get("/orders").text)
        fresh = self.client()
        helpers.scan_table(fresh, table.qr_token)
        self.assertEqual(fresh.get("/menu").status_code, 200)
        self.assertEqual(fresh.get("/orders").status_code, 200)

    def test_legacy_customer_cookie_without_qr_requires_rescan(self):
        from app.backend.security import CookieService

        alice = self.scan()
        sid = CookieService.read_cookie(alice.cookies.get("cust_session"), helpers.SECRET, "cust")["sid"]
        legacy = CookieService.make_cookie(
            {"sid": sid, "tid": self.ids["table_id"], "gen": 1},
            helpers.SECRET, "cust", 3600,
        )
        bad = self.client()
        bad.cookies.set("cust_session", legacy)
        r = bad.get("/menu", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/")
        self.assertEqual(bad.post("/orders", data={"cart": "{}"}, follow_redirects=False).status_code, 403)

    def test_table_auto_opens_after_one_hour_once_served(self):
        import time as _time
        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False)
        with self.app.state.database.new_session() as db_s:
            from app.backend.services import OrderService
            from app.backend.repositories import OrderRepository
            OrderService(db_s).set_status(1, "served")
            with db_s.begin():
                OrderRepository(db_s).get_order(1).updated_at = int(_time.time()) - 3601
                db_s.flush()
        # within the hour? we're past it: old phone loses access, admin board auto-opens table
        r = alice.get("/orders", follow_redirects=False)
        self.assertEqual(r.status_code, 403)
        self.assertIn("sitting", r.text.lower())
        admin = self.admin()
        tables_page = admin.get("/admin/tables").text
        self.assertIn("Sitting #2", tables_page)
        self.assertIn("No orderer yet", tables_page)
        # same QR starts a fresh sitting for the next group
        bob = self.scan()
        r = bob.get("/orders", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/menu?info=", r.headers["location"])
        self.assertIn("No orders yet for this table", bob.get("/orders").text)
        r = bob.post("/orders", data={"cart": json.dumps({str(self.ids["paneer"]): 1})}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        page = bob.get("/orders").text
        self.assertNotIn("Order #1", page)
        self.assertIn("220.00", page)
        # admin individual receipt of the old served order still works
        self.assertEqual(admin.get("/admin/orders/1/receipt").status_code, 200)

    def test_customer_download_receipt_pdf_scoped_to_current_sitting(self):
        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 1, str(self.ids["coke"]): 2})}, follow_redirects=False)
        r = alice.get("/orders/1/receipt")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        self.assertIn("attachment", r.headers.get("content-disposition", ""))
        self.assertIn("receipt-order-1.pdf", r.headers.get("content-disposition", ""))
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertGreater(len(r.content), 1000)
        page = alice.get("/orders").text
        self.assertIn("Download receipt", page)
        self.assertIn("Download table receipt", page)

        # second order in same sitting merges into the table receipt PDF
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["water"]): 2})}, follow_redirects=False)
        r = alice.get("/orders/receipt")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertEqual(r.headers.get("cache-control"), "no-store")
        self.assertIn("attachment", r.headers.get("content-disposition", ""))
        self.assertIn("table-receipt-Table-1-sitting-1.pdf", r.headers.get("content-disposition", ""))
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertGreater(len(r.content), 1000)

        other = self.client()
        helpers.scan_table(other, self.ids["qr_token"])
        self.assertEqual(other.get("/orders/999/receipt", follow_redirects=False).status_code, 404)

        admin = self.admin()
        r = admin.get(f"/admin/tables/{self.ids['table_id']}/receipt")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertIn("inline", r.headers.get("content-disposition", ""))
        self.assertIn("table-receipt-Table-1-sitting-1.pdf", r.headers.get("content-disposition", ""))
        self.assertTrue(r.content.startswith(b"%PDF"))

        with self.app.state.database.new_session() as db_s:
            from app.backend.services import OrderService, TableService
            OrderService(db_s).set_status(1, "served")
            OrderService(db_s).set_status(2, "served")
            TableService(db_s).close_table(self.ids["table_id"])
        self.assertEqual(alice.get("/orders/1/receipt", follow_redirects=False).status_code, 403)
        self.assertEqual(alice.get("/orders/receipt", follow_redirects=False).status_code, 403)

        r = admin.get("/admin/orders/1/receipt")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertIn("inline", r.headers.get("content-disposition", ""))
        self.assertIn("receipt-order-1.pdf", r.headers.get("content-disposition", ""))
        self.assertTrue(r.content.startswith(b"%PDF"))
        self.assertEqual(admin.get(f"/admin/tables/{self.ids['table_id']}/receipt", follow_redirects=False).status_code, 404)
        self.assertEqual(self.client().get("/admin/orders/1/receipt", follow_redirects=False).status_code, 303)
        self.assertEqual(admin.get("/admin/orders/999/receipt", follow_redirects=False).status_code, 404)

    def test_customer_one_minute_edit_window_and_parsing(self):
        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 1, str(self.ids["coke"]): 2})}, follow_redirects=False)

        for bad in ({f"item_{self.ids['coke']}": "xyz"}, {"item_abc": "2"}):
            r = alice.post("/orders/1/items", data=bad, follow_redirects=False)
            self.assertEqual(r.status_code, 303)
            self.assertIn("err=", r.headers["location"])
        self.assertIn("330.00", alice.get("/orders").text)

        # within one minute, owner can change quantities (snapshot prices preserved)
        r = alice.post("/orders/1/items", data={
            f"item_{self.ids['biryani']}": "2", f"item_{self.ids['coke']}": "1",
        }, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertNotIn("err=", r.headers["location"])
        page = alice.get("/orders").text
        self.assertIn("540.00", page)
        self.assertIn("2 ×", page)
        self.assertIn("250.00 each", page)
        self.assertIn("40.00 each", page)

        # cannot add brand-new items from customer edit; cannot use qty 0 (Delete button instead)
        r = alice.post("/orders/1/items", data={f"item_{self.ids['water']}": "1"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("already+on+this+order", r.headers["location"])
        r = alice.post("/orders/1/items", data={f"item_{self.ids['coke']}": "0"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("Delete+button", r.headers["location"])
        self.assertIn("540.00", alice.get("/orders").text)

        # explicit Delete button removes the line
        r = alice.post(f"/orders/1/items/{self.ids['coke']}/delete", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertNotIn("err=", r.headers["location"])
        page = alice.get("/orders").text
        self.assertIn("500.00", page)
        self.assertNotIn(f'name="item_{self.ids["coke"]}"', page)
        # cannot delete the last remaining item
        r = alice.post(f"/orders/1/items/{self.ids['biryani']}/delete", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=", r.headers["location"])

        # expire the one-minute window -> locked with simple counter message
        import time as _time
        with self.app.state.database.new_session() as db_s:
            from app.backend.repositories import OrderRepository
            with db_s.begin():
                order = OrderRepository(db_s).get_order(1)
                order.created_at = int(_time.time()) - 61
                db_s.flush()
        page = alice.get("/orders").text
        self.assertIn("one minute to change this order has passed", page)
        self.assertIn("counter", page)
        self.assertNotIn("Change this order", page)
        for call in (
            lambda: alice.post("/orders/1/items", data={f"item_{self.ids['biryani']}": "1"}, follow_redirects=False),
            lambda: alice.post(f"/orders/1/items/{self.ids['biryani']}/delete", follow_redirects=False),
        ):
            r = call()
            self.assertEqual(r.status_code, 303)
            self.assertIn("err=", r.headers["location"])
            self.assertIn("counter", r.headers["location"])
        self.assertIn("500.00", alice.get("/orders").text)

        # fresh order locks the moment kitchen starts preparing
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["water"]): 1})}, follow_redirects=False)
        with self.app.state.database.new_session() as db_s:
            from app.backend.services import OrderService
            OrderService(db_s).set_status(2, "preparing")
        page = alice.get("/orders").text
        self.assertIn("being prepared", page)
        self.assertIn("counter", page)
        r = alice.post("/orders/2/items", data={f"item_{self.ids['water']}": "2"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=", r.headers["location"])
        r = alice.post(f"/orders/2/items/{self.ids['water']}/delete", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=", r.headers["location"])

    def test_malicious_cart_and_drink_fields(self):
        from app.backend.security import RateLimitPolicy
        self.app.state.rate_limit_config.order_place_session = RateLimitPolicy("order_place_session", 100, 60)
        self.app.state.rate_limit_config.order_place_table = RateLimitPolicy("order_place_table", 100, 60)
        alice = self.scan()
        for cart in ("not json", "[1,2]", "null", json.dumps({str(self.ids["biryani"]): True}),
                     json.dumps({str(self.ids["biryani"]): "2"}), json.dumps({str(self.ids["biryani"]): 2.5}),
                     json.dumps({"999999999999999999999999999999": 1}), "{}"):
            r = alice.post("/orders", data={"cart": cart}, follow_redirects=False)
            self.assertEqual(r.status_code, 303, cart)
            self.assertIn("err=", r.headers["location"], cart)
        r = alice.post("/orders/99999999999999999999999/items", data={f"item_{self.ids['coke']}": "1"}, follow_redirects=False)
        self.assertEqual(r.status_code, 404)
        r = alice.post("/orders/abc/items", data={f"item_{self.ids['coke']}": "1"}, follow_redirects=False)
        self.assertEqual(r.status_code, 422)
        with self.app.state.database.new_session() as s:
            from app.backend.services import OrderService
            self.assertEqual(OrderService(s).get_customer_orders(self.ids["table_id"], 1, "x" * 32).orders, [])

    def test_no_xss_and_no_session_id_leak(self):
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            from app.backend.schemas import ItemIn
            MenuService(s).save_item(ItemIn(category_id=self.ids["main_id"], name="<script>alert(1)</script>", price="10.00"))
        alice = self.scan()
        r = alice.get("/menu")
        self.assertNotIn("<script>alert(1)</script>", r.text)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", r.text)
        r = alice.get("/menu?err=<script>alert(2)</script>")
        self.assertNotIn("<script>alert(2)</script>", r.text)
        self.assertIn("&lt;script&gt;alert(2)&lt;/script&gt;", r.text)
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False)
        from app.backend.security import CookieService
        sid = CookieService.read_cookie(alice.cookies.get("cust_session"), helpers.SECRET, "cust")["sid"]
        self.assertNotIn(sid, alice.get("/orders").text)

    def test_cookie_tamper_domain_and_restart_persistence(self):
        alice = self.scan()
        raw = alice.cookies.get("cust_session")
        tampered = raw[:-2] + ("AA" if raw[-2:] != "AA" else "BB")
        bad = self.client()
        bad.cookies.set("cust_session", tampered)
        self.assertEqual(bad.get("/menu", follow_redirects=False).status_code, 303)
        self.assertEqual(bad.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False).status_code, 403)

        from app.backend.security import CookieService
        adm_cookie = CookieService.make_cookie({}, helpers.SECRET, "adm", 3600)
        c = self.client()
        c.cookies.set("cust_session", adm_cookie)
        self.assertEqual(c.get("/menu", follow_redirects=False).status_code, 303)

        # restart persistence with generated secret file
        with tempfile.TemporaryDirectory() as other:
            app1, _ = helpers.make_app(other, secret_key=None)
            c1 = helpers.test_client(app1)
            try:
                helpers.scan_table(c1, helpers.seed_menu_and_table(app1)["qr_token"])
                cookies = dict(c1.cookies)
            finally:
                c1.close()
            key_file = Path(other) / "secret.key"
            self.assertTrue(key_file.exists())
            self.assertEqual(os.stat(key_file).st_mode & 0o777, 0o600)
            app2, _ = helpers.make_app(other, secret_key=None)
            c2 = helpers.test_client(app2)
            try:
                for k, v in cookies.items():
                    c2.cookies.set(k, v)
                self.assertEqual(c2.get("/menu").status_code, 200)
            finally:
                c2.close()
            app1.state.database.dispose()
            app2.state.database.dispose()


class AdminAppTests(HttpBase):
    def test_admin_auth_required_and_login_logout(self):
        anon = self.client()
        for path in (
            "/admin", "/admin/orders", "/admin/orders/live", "/admin/orders/1/edit",
            "/admin/orders/1/receipt", "/admin/menu", "/admin/tables", "/admin/tables/1/receipt",
            "/admin/tables/qr", "/admin/settings",
        ):
            r = anon.get(path, follow_redirects=False)
            self.assertEqual(r.status_code, 303, path)
            self.assertEqual(r.headers["location"], "/admin/login")
        for path, data in (
            ("/admin/orders/1/status", {"new_status": "served"}),
            ("/admin/orders/1/items", {f"item_{self.ids['coke']}": "1"}),
            ("/admin/orders/1/items/add", {"item_id": "1", "qty": "1"}),
            ("/admin/orders/1/items/1/delete", {}),
            ("/admin/categories", {"name": "Dessert"}),
            ("/admin/categories/1/update", {"name": "X"}),
            ("/admin/categories/1/delete", {}),
            ("/admin/items", {"category_id": "1", "name": "X", "price": "1"}),
            ("/admin/items/1/update", {"category_id": "1", "name": "X", "price": "1"}),
            ("/admin/items/1/delete", {}),
            ("/admin/tables", {"name": "T99"}),
            ("/admin/tables/1/reset-orderer", {}),
            ("/admin/tables/1/rotate-qr", {}),
            ("/admin/tables/1/close", {}),
            ("/admin/notifications/read", {}),
            ("/admin/settings", {"currency_code": "USD", "currency_symbol": "$"}),
            ("/admin/settings/password", {
                "current_password": "x", "new_password": "newpassword1", "confirm_password": "newpassword1",
            }),
            ("/admin/logout-all", {}),
        ):
            r = anon.post(path, data=data, follow_redirects=False)
            self.assertEqual(r.status_code, 401, path)
        self.assertEqual(anon.get("/admin/orders", follow_redirects=False).status_code, 303)

        cust = self.scan()
        r = cust.get("/admin/orders", follow_redirects=False)
        self.assertEqual(r.status_code, 303)

        r = anon.post("/admin/login", data={"password": "wrong"}, follow_redirects=False)
        self.assertEqual(r.status_code, 401)
        self.assertIsNone(anon.cookies.get("adm_session"))
        helpers.login_admin(anon)
        self.assertEqual(anon.get("/admin/orders").status_code, 200)
        r = anon.post("/admin/logout", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(anon.get("/admin/orders", follow_redirects=False).status_code, 303)

        # Customer cookie value can't be admin cookie
        c2 = self.client()
        c2.cookies.set("adm_session", cust.cookies.get("cust_session"))
        self.assertEqual(c2.get("/admin/orders", follow_redirects=False).status_code, 303)

        with tempfile.TemporaryDirectory() as other:
            app_no, _ = helpers.make_app(other, admin_password=None)
            c3 = helpers.test_client(app_no)
            try:
                r = c3.get("/admin/login")
                self.assertEqual(r.status_code, 200)
                self.assertIn("ADMIN_PASSWORD", r.text)
                c4 = self.client()
                self.assertNotIn('value="admin"', c4.get("/admin/login").text)
                self.assertEqual(c3.post("/admin/login", data={"password": "admin"}, follow_redirects=False).status_code, 401)
            finally:
                c3.close()
                app_no.state.database.dispose()

    def test_checkboxes_unchecked_and_missing_file_no_422(self):
        admin = self.admin()
        r = admin.post("/admin/categories", data={"name": "Dessert", "sort_order": "5", "is_active": "on"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            cats = {c.name: c for c in MenuService(s).get_menu(include_hidden=True)}
            self.assertTrue(cats["Dessert"].is_active)
        cid = cats["Dessert"].id
        r = admin.post(f"/admin/categories/{cid}/update", data={"name": "Dessert", "sort_order": "5", "is_active": "on"}, follow_redirects=False)

        # item create without files or checkboxes
        r = admin.post("/admin/items", data={"category_id": str(self.ids["main_id"]), "name": "No Photo Dish", "price": "19.99"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            items = {i.name: i for c in MenuService(s).get_menu(include_hidden=True) for i in c.items}
            self.assertIsNone(items["No Photo Dish"].image_file)
            self.assertFalse(items["No Photo Dish"].is_veg)
            self.assertFalse(items["No Photo Dish"].is_available)
            nid = items["No Photo Dish"].id

        r = admin.post(f"/admin/items/{nid}/update",
                       data={"category_id": str(self.ids["main_id"]), "name": "No Photo Dish", "price": "19.99", "is_veg": "on", "is_available": "on"},
                       files={"image": ("dish.png", PNG_BYTES, "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            item = next(i for c in MenuService(s).get_menu(include_hidden=True) for i in c.items if i.id == nid)
            self.assertIsNotNone(item.image_file)
            self.assertNotIn("/", item.image_file)
            self.assertTrue(item.is_veg)
            self.assertTrue(item.is_available)
            img_name = item.image_file
        r = admin.get(f"/uploads/{img_name}")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "image/jpeg")
        with Image.open(io.BytesIO(r.content)) as saved:
            self.assertEqual(saved.size, (480, 480))

        # remove photo
        r = admin.post(f"/admin/items/{nid}/update",
                       data={"category_id": str(self.ids["main_id"]), "name": "No Photo Dish", "price": "19.99", "is_veg": "on", "is_available": "on", "remove_image": "on"},
                       follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            item = next(i for c in MenuService(s).get_menu(include_hidden=True) for i in c.items if i.id == nid)
            self.assertIsNone(item.image_file)
        self.assertEqual(admin.get(f"/uploads/{img_name}").status_code, 404)

    def test_image_upload_rejections_and_category_delete(self):
        admin = self.admin()
        before = set(os.listdir(self.app.state.upload_dir))
        r = admin.post("/admin/items", data={"category_id": str(self.ids["main_id"]), "name": "Evil", "price": "10.00"},
                       files={"image": ("evil.png", b"#!/bin/sh\necho pwn", "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(set(os.listdir(self.app.state.upload_dir)), before)

        r = admin.post("/admin/items", data={"category_id": str(self.ids["main_id"]), "name": "Good", "price": "10.00"},
                       files={"image": ("good.png", PNG_BYTES, "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            items = {i.name: i for c in MenuService(s).get_menu(include_hidden=True) for i in c.items}
            good_id, good_img = items["Good"].id, items["Good"].image_file
        big = PNG_BYTES + b"0" * (5 * 1024 * 1024)
        r = admin.post(f"/admin/items/{good_id}/update", data={"category_id": str(self.ids["main_id"]), "name": "Good", "price": "10.00", "is_available": "on"},
                       files={"image": ("big.png", big, "image/png")}, follow_redirects=False)
        self.assertEqual(r.status_code, 400)
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            item = next(i for c in MenuService(s).get_menu(include_hidden=True) for i in c.items if i.id == good_id)
            self.assertEqual(item.image_file, good_img)
        # delete category removes image
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            service = MenuService(s, self.app.state.image_store)
            cid = service.save_category(__import__("app.backend.schemas", fromlist=["CategoryIn"]).CategoryIn(name="Temp", sort_order=9))
            service.save_item(
                __import__("app.backend.schemas", fromlist=["ItemIn"]).ItemIn(category_id=cid, name="TItem", price="5.00"),
                image_data=PNG_BYTES,
            )
            temp_item = next(i for c in service.get_menu(include_hidden=True) if c.id == cid for i in c.items)
            temp_img = temp_item.image_file
        r = admin.post(f"/admin/categories/{cid}/delete", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertFalse((self.app.state.upload_dir / temp_img).exists())
        self.assertFalse((self.app.state.upload_dir / (temp_img[:-4] + "-thumb.jpg")).exists())

    def test_menu_form_errors_still_redirect_for_non_js_forms(self):
        admin = self.admin()
        r = admin.post("/admin/items", data={
            "category_id": str(self.ids["main_id"]), "name": "Bad price", "price": "abc",
        }, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=", r.headers["location"])

    def test_admin_menu_renders_item_and_category_dialogs(self):
        admin = self.admin()
        html = admin.get("/admin/menu").text
        for marker in (
            'id="add-category-dialog"', 'id="add-item-dialog"',
            f'id="edit-item-{self.ids["biryani"]}"',
            f'id="edit-category-{self.ids["main_id"]}"',
            f'action="/admin/items/{self.ids["biryani"]}/update"',
            f'action="/admin/categories/{self.ids["main_id"]}/update"',
            'class="menu-dialog"',
        ):
            self.assertIn(marker, html)
        self.assertNotIn("edit-drawer", html)
        self.assertNotIn("admin-create-grid", html)
        self.assertIn('value="Biryani"', html)
        self.assertIn('value="250.00"', html)
        self.assertIn("Slow-cooked dum biryani with saffron rice", html)

    def test_menu_forms_keep_error_messages_and_log_events(self):
        admin = self.admin()
        with self.assertLogs("restaurant.menu", level="INFO") as logs:
            bad = admin.post("/admin/categories", data={
                "name": "Dessert", "sort_order": "bad",
            }, follow_redirects=False)
            ok = admin.post("/admin/categories", data={
                "name": "Dessert", "sort_order": "5", "is_active": "on",
            }, follow_redirects=False)
        self.assertEqual(bad.status_code, 303)
        self.assertEqual(unquote_plus(bad.headers["location"]).split("err=", 1)[1],
                         "Sort order must be a whole number.")
        self.assertEqual(ok.status_code, 303)
        self.assertIn("ok=Category+added.", ok.headers["location"])
        output = "\n".join(logs.output)
        self.assertIn("menu_category_create_rejected", output)
        self.assertIn("menu_category_created", output)

    def test_admin_order_and_table_events_use_module_loggers(self):
        admin = self.admin()
        with self.assertLogs("restaurant.tables", level="INFO") as table_logs:
            table = admin.post("/admin/tables", data={"name": "Logger Table"},
                               follow_redirects=False)
        self.assertEqual(table.status_code, 303)
        self.assertIn("table_created", "\n".join(table_logs.output))

        customer = self.scan()
        customer.post("/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 1})},
                      follow_redirects=False)
        with self.assertLogs("restaurant.orders", level="INFO") as order_logs:
            status = admin.post("/admin/orders/1/status", data={"new_status": "preparing"},
                                follow_redirects=False)
        self.assertEqual(status.status_code, 303)
        self.assertIn("order_status_changed", "\n".join(order_logs.output))

    def test_behavior_logs_include_subject_and_where_context(self):
        admin = self.admin()
        with self.assertLogs("restaurant.menu", level="INFO") as logs:
            added = admin.post("/admin/categories", data={
                "name": "Dessert Detail", "sort_order": "5", "is_active": "on",
            }, follow_redirects=False)
        self.assertEqual(added.status_code, 303)
        output = "\n".join(logs.output)
        self.assertIn("menu_category_created", output)
        self.assertIn("method=POST path='<admin>/categories'", output)
        self.assertIn("category_id=", output)
        self.assertIn("name='Dessert Detail'", output)

        with self.assertLogs("restaurant.tables", level="INFO") as logs:
            created = admin.post("/admin/tables", data={"name": "Detail Table"},
                                 follow_redirects=False)
        self.assertEqual(created.status_code, 303)
        output = "\n".join(logs.output)
        self.assertIn("table_created", output)
        self.assertIn("table_id=", output)
        self.assertIn("name='Detail Table'", output)

        customer = self.scan()
        with self.assertLogs("restaurant.orders", level="INFO") as logs:
            placed = customer.post(
                "/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 1})},
                follow_redirects=False,
            )
        self.assertEqual(placed.status_code, 303)
        output = "\n".join(logs.output)
        self.assertIn("order_placed", output)
        self.assertIn("method=POST path='/orders'", output)
        self.assertIn("order_id=", output)
        self.assertIn(f"table_id={self.ids['table_id']}", output)
        self.assertIn("generation=1", output)
        self.assertIn("cust_sid=", output)

        with self.assertLogs("restaurant.orders", level="INFO") as logs:
            status = admin.post(
                "/admin/orders/1/status", data={"new_status": "preparing"},
                follow_redirects=False,
            )
        self.assertEqual(status.status_code, 303)
        output = "\n".join(logs.output)
        self.assertIn("order_status_changed", output)
        self.assertIn("method=POST path='<admin>/orders/1/status'", output)
        self.assertIn("order_id=1", output)
        self.assertIn("status='preparing'", output)

        with self.assertLogs("restaurant.auth", level="INFO") as logs:
            saved = admin.post(
                "/admin/settings", data={"currency_code": "INR", "currency_symbol": "Rs"},
                follow_redirects=False,
            )
        self.assertEqual(saved.status_code, 303)
        output = "\n".join(logs.output)
        self.assertIn("settings_updated", output)
        self.assertIn("currency_code=INR", output)

    def test_blank_price_and_blank_qty_handling(self):
        admin = self.admin()
        for bad in ("abc", "NaN", "Infinity", "-5", "1.999", ""):
            r = admin.post("/admin/items", data={"category_id": str(self.ids["main_id"]), "name": f"Bad {bad}", "price": bad}, follow_redirects=False)
            self.assertEqual(r.status_code, 303)
            self.assertIn("err=", r.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import MenuService
            names = {i.name for c in MenuService(s).get_menu(include_hidden=True) for i in c.items}
            self.assertNotIn("Bad abc", names)
            self.assertNotIn("Bad ", names)

        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 1, str(self.ids["coke"]): 1})}, follow_redirects=False)
        r = admin.post("/admin/orders/1/items", data={f"item_{self.ids['biryani']}": "", f"item_{self.ids['coke']}": "1", "reason": "cleanup"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertNotIn("err=", r.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import OrderService
            order = OrderService(s).get_admin_order(1)
            self.assertEqual({ln.item_id for ln in order.lines}, {self.ids["coke"]})

    def test_double_status_submit_redirects_cleanly(self):
        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False)
        a1 = self.admin()
        a2 = self.client()
        a2.cookies.set("adm_session", a1.cookies.get("adm_session"))
        r1 = a1.post("/admin/orders/1/status", data={"new_status": "preparing"}, follow_redirects=False)
        r2 = a2.post("/admin/orders/1/status", data={"new_status": "preparing"}, follow_redirects=False)
        self.assertEqual(r1.status_code, 303)
        self.assertEqual(r2.status_code, 303)
        self.assertEqual(r1.headers["location"], "/admin/orders?ok=Order+updated.")
        self.assertIn("err=", r2.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import OrderService
            self.assertEqual(OrderService(s).get_admin_order(1).status, "preparing")

    def test_table_actions_stay_visible_and_disable_when_unavailable(self):
        admin = self.admin()
        table_id = self.ids["table_id"]
        reset_url = f"/admin/tables/{table_id}/reset-orderer"
        receipt_url = f"/admin/tables/{table_id}/receipt"

        orders_page = admin.get("/admin/orders").text
        tables_page = admin.get("/admin/tables").text
        for path, page in (("/admin/orders", orders_page), ("/admin/tables", tables_page)):
            self.assertIn(f'action="{reset_url}"', page, path)
            self.assertIn('disabled title="No active orderer to reset">Reset orderer</button>', page, path)
            self.assertIn(f"/admin/tables/{table_id}/close", page, path)
        self.assertIn('disabled title="No billable orders to print">Print table receipt</button>', tables_page)
        self.assertNotIn(receipt_url, tables_page)
        self.assertIn(f"/admin/tables/{table_id}/rotate-qr", tables_page)

        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False)
        orders_page = admin.get("/admin/orders").text
        tables_page = admin.get("/admin/tables").text
        for path, page in (("/admin/orders", orders_page), ("/admin/tables", tables_page)):
            self.assertIn(f'action="{reset_url}"', page, path)
            self.assertNotIn("No active orderer to reset", page, path)
            self.assertIn("Orderer locked", page, path)
        self.assertIn(f'href="{receipt_url}"', tables_page)
        self.assertNotIn("No billable orders to print", tables_page)

        r = admin.post(reset_url, data={"return_to": "/admin/orders"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        orders_page = admin.get("/admin/orders").text
        tables_page = admin.get("/admin/tables").text
        for path, page in (("/admin/orders", orders_page), ("/admin/tables", tables_page)):
            self.assertIn(f'action="{reset_url}"', page, path)
            self.assertIn('disabled title="No active orderer to reset">Reset orderer</button>', page, path)
            self.assertIn(f"/admin/tables/{table_id}/close", page, path)
        self.assertIn("Order #1", orders_page)
        self.assertIn('<span class="pill stone">Open</span>', orders_page)
        self.assertIn("No orderer yet", tables_page)
        self.assertIn(f"/admin/tables/{table_id}/rotate-qr", tables_page)
        self.assertIn(f'href="{receipt_url}"', tables_page)

    def test_return_to_open_redirect_blocked(self):
        admin = self.admin()
        for bad in ("https://evil.com", "//evil.com", "/admin/orders?next=https://evil.com", "javascript:alert(1)"):
            r = admin.post(f"/admin/tables/{self.ids['table_id']}/reset-orderer", data={"return_to": bad}, follow_redirects=False)
            self.assertEqual(r.status_code, 303)
            self.assertTrue(r.headers["location"].startswith("/admin/tables"), r.headers["location"])
            self.assertNotIn("evil.com", r.headers["location"])
        r = admin.post(f"/admin/tables/{self.ids['table_id']}/reset-orderer", data={"return_to": "/admin/orders"}, follow_redirects=False)
        self.assertTrue(r.headers["location"].startswith("/admin/orders"))

    def test_admin_analytics_reports_page(self):
        anon = self.client()
        r = anon.get("/admin/analytics", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/admin/login")
        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 1, str(self.ids["coke"]): 1})}, follow_redirects=False)
        with self.app.state.database.new_session() as s:
            from app.backend.services import OrderService
            OrderService(s).set_status(1, "served")
        admin = self.admin()
        r = admin.get("/admin/analytics")
        self.assertEqual(r.status_code, 200)
        for text in ("Reports &amp; earnings", "Earnings · selected day", "290.00", "Best sellers", "Coke", "Biryani",
                     'class="chart-svg"', "cal-grid", "Open right now", "Coke",
                     'aria-current="date"', 'class="chart-scroll"', "View chart data",
                     "Daily earnings for the 14 days ending", "Sales by hour for"):
            self.assertIn(text, r.text)
        self.assertIn('class="cal-scroll" tabindex="0" role="region"', r.text)
        self.assertIn("scroll sideways", r.text.lower())
        self.assertIn("/analytics", admin.get("/admin/orders").text)
        html = admin.get("/admin/analytics").text
        self.assertNotIn('type="hidden" name="month"', html)
        other_month = (date.today().replace(day=1) - timedelta(days=1)).isoformat()
        r = admin.get(f"/admin/analytics?date={other_month}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(f'value="{other_month}"', r.text)
        self.assertEqual(admin.get("/admin/analytics?date=bad&month=bad").status_code, 200)
        self.assertEqual(admin.get("/admin/analytics?date=9999-12-25").status_code, 200)
        self.assertEqual(admin.get("/admin/analytics?date=0001-01-20").status_code, 200)

    def test_admin_orders_board_and_item_edit(self):
        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 2, str(self.ids["coke"]): 1})}, follow_redirects=False)
        admin = self.admin()
        r = admin.get("/admin/orders")
        self.assertEqual(r.status_code, 200)
        self.assertIn('data-refresh-seconds="10"', r.text)
        self.assertNotIn('http-equiv="refresh"', r.text)
        self.assertIn("Biryani", r.text)
        self.assertIn("540.00", r.text)
        self.assertIn("Edit items", r.text)
        self.assertIn("disabled", r.text)
        self.assertIn('<input type="hidden" name="version" value="1">', r.text)
        self.assertEqual(r.text.count('name="generation" value="1"'), 2)
        for marker in ('id="notif-bell"', 'id="notif-badge"', 'id="notif-panel"', 'id="notif-toasts"',
                       'id="notif-sound"', 'data-order-id="1"', 'data-table="Table 1"', 'data-total-cents="54000"'):
            self.assertIn(marker, r.text)
        self.assertIn('id="notif-bell"', admin.get("/admin/menu").text)
        self.assertIn('src="/static/confirm.js"', r.text)
        self.assertIn('src="/static/confirm.js"', alice.get("/orders").text)
        self.assertNotIn("window.confirm", r.text)
        self.assertNotIn("window.confirm", alice.get("/orders").text)
        r = admin.post("/admin/orders/1/status", data={"new_status": "preparing", "version": "1"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        r = admin.get("/admin/orders/1/edit")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn('http-equiv="refresh"', r.text)
        self.assertNotIn("Set a quantity to 0", r.text)
        self.assertEqual(r.text.count('name="reason"'), 1)
        self.assertIn("novalidate", r.text)
        self.assertIn('name="add_item_id"', r.text)
        self.assertIn('name="add_qty"', r.text)
        self.assertIn('data-confirm-title="Delete item?"', r.text)
        self.assertIn('aria-describedby="order-change-hint order-change-error"', r.text)
        self.assertIn('<input type="hidden" name="version" value="2">', r.text)
        self.assertIn(f'name="item_{self.ids["biryani"]}"', r.text)
        self.assertIn(f'name="item_{self.ids["coke"]}"', r.text)
        self.assertIn(f'formaction="/admin/orders/1/items/{self.ids["coke"]}/delete"', r.text)
        self.assertIn('formaction="/admin/orders/1/items/add"', r.text)
        self.assertIn('min="1"', r.text)
        # stale admin status form from version 1 is rejected
        r = admin.post("/admin/orders/1/status", data={"new_status": "served", "version": "1"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("changed in another window", unquote_plus(r.headers["location"]))
        # update biryani qty; delete coke with its explicit Delete button endpoint
        r = admin.post("/admin/orders/1/items", data={f"item_{self.ids['biryani']}": "3", f"item_{self.ids['coke']}": "1", "version": "2", "reason": "Table asked"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/admin/orders/1/edit?ok="), r.headers["location"])
        r = admin.post(f"/admin/orders/1/items/{self.ids['coke']}/delete", data={"version": "3", "reason": "Coke unavailable"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/admin/orders/1/edit?ok="), r.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import OrderService
            order = OrderService(s).get_admin_order(1)
            self.assertEqual(order.total_cents, 75000)
            self.assertEqual({ln.item_id: ln.qty for ln in order.lines}, {self.ids["biryani"]: 3})
        self.assertEqual(admin.get("/admin/tables").text.count('name="generation" value="1"'), 3)
        # cannot delete the last remaining line; UI also disables it with guidance
        one_line = admin.get("/admin/orders/1/edit").text
        self.assertIn('title="An order must keep at least one item.', one_line)
        self.assertIn("Cancel order on the Orders board", one_line)
        r = admin.post(f"/admin/orders/1/items/{self.ids['biryani']}/delete", data={"reason": "test"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=", r.headers["location"])
        # adding paneer via the add-item form works while placed/preparing
        r = admin.post("/admin/orders/1/items/add", data={"item_id": str(self.ids["paneer"]), "qty": "1", "reason": "Added paneer"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/admin/orders/1/edit?ok="), r.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import OrderService
            self.assertEqual({ln.item_id: ln.qty for ln in OrderService(s).get_admin_order(1).lines},
                             {self.ids["biryani"]: 3, self.ids["paneer"]: 1})

        # delete biryani menu item then edit page shows orphan line
        r = admin.post(f"/admin/items/{self.ids['biryani']}/delete", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        r = admin.get("/admin/orders/1/edit")
        self.assertEqual(r.status_code, 200)
        self.assertIn("No longer on menu", r.text)
        self.assertIn(f'name="item_{self.ids["biryani"]}" value="3"', r.text)
        r = admin.post("/admin/orders/1/items", data={f"item_{self.ids['biryani']}": "3", "reason": "Keep orphan line"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        with self.app.state.database.new_session() as s:
            from app.backend.services import OrderService
            order = OrderService(s).get_admin_order(1)
            by_id = {ln.item_id: ln for ln in order.lines}
            self.assertEqual(by_id[self.ids["biryani"]].unit_price_cents, 25000)
            self.assertIn(self.ids["paneer"], by_id)

        admin.post("/admin/orders/1/status", data={"new_status": "served"}, follow_redirects=False)
        r = admin.post("/admin/orders/1/status", data={"new_status": "preparing"}, follow_redirects=False)
        self.assertIn("err=", r.headers["location"])
        r = admin.get("/admin/orders/1/edit")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(f'action="/admin/orders/1/items"', r.text)
        r = admin.post("/admin/orders/1/items", data={f"item_{self.ids['paneer']}": "2"}, follow_redirects=False)
        self.assertIn("err=", r.headers["location"])
        r = admin.post(f"/admin/orders/1/items/{self.ids['paneer']}/delete", follow_redirects=False)
        self.assertIn("err=", r.headers["location"])
        r = admin.post("/admin/orders/1/items/add", data={"item_id": str(self.ids["coke"]), "qty": "1"}, follow_redirects=False)
        self.assertIn("err=", r.headers["location"])

    def test_admin_live_polling_endpoint(self):
        admin = self.admin()
        r = admin.get("/admin/orders/live")
        self.assertEqual(r.status_code, 200)
        empty = r.json()
        self.assertEqual((empty["orders"], empty["notifications"], empty["unread_count"]), ([], [], 0))
        self.assertIn(f'data-revision="{empty["revision"]}"', admin.get("/admin/orders").text)

        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False)
        live = admin.get("/admin/orders/live").json()
        self.assertNotEqual(live["revision"], empty["revision"])
        self.assertEqual(live["unread_count"], 1)
        self.assertEqual(len(live["notifications"]), 1)
        notification = live["notifications"][0]
        self.assertEqual(set(notification), {"id", "table_name", "total_cents", "created_at"})
        self.assertEqual((notification["id"], notification["table_name"], notification["total_cents"]),
                         (1, "Table 1", 4000))
        self.assertEqual(len(live["orders"]), 1)
        order = live["orders"][0]
        self.assertEqual(set(order), {"id", "table_name", "total_cents", "status"})
        self.assertEqual((order["id"], order["table_name"], order["total_cents"], order["status"]),
                         (1, "Table 1", 4000, "placed"))
        self.assertEqual(admin.get("/admin/orders/live").json()["revision"], live["revision"])

        admin.post("/admin/orders/1/status", data={"new_status": "preparing", "version": "1"}, follow_redirects=False)
        changed = admin.get("/admin/orders/live").json()
        self.assertNotEqual(changed["revision"], live["revision"])
        self.assertEqual(changed["orders"][0]["status"], "preparing")

        admin.post("/admin/orders/1/status", data={"new_status": "served", "version": "2"}, follow_redirects=False)
        served = admin.get("/admin/orders/live").json()
        self.assertEqual(served["orders"], [])
        self.assertNotEqual(served["revision"], changed["revision"])
        self.assertEqual(len(served["notifications"]), 1)

        r = admin.post("/admin/notifications/read")
        self.assertEqual(r.status_code, 204)
        read = admin.get("/admin/orders/live").json()
        self.assertEqual((read["unread_count"], len(read["notifications"])), (0, 1))
        self.assertEqual(read["notifications"][0]["id"], 1)

    def test_admin_order_edit_aliases_and_cancelled_recent_receipt(self):
        alice = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 1})}, follow_redirects=False)
        admin = self.admin()
        page = admin.get("/admin/orders/1/edit").text
        self.assertEqual(page.count('name="reason"'), 1)
        self.assertIn('name="add_item_id"', page)
        self.assertIn('name="add_qty"', page)
        self.assertIn("Cancel order on the Orders board", page)
        r = admin.post("/admin/orders/1/items/add", data={
            "add_item_id": str(self.ids["coke"]), "add_qty": "2",
            "version": "1", "reason": "Add drinks",
        }, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/admin/orders/1/edit?ok="), r.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import OrderService
            lines = {ln.item_id: ln.qty for ln in OrderService(s).get_admin_order(1).lines}
            self.assertEqual(lines, {self.ids["biryani"]: 1, self.ids["coke"]: 2})
        r = admin.post("/admin/orders/1/items", data={
            f"item_{self.ids['biryani']}": "2", f"item_{self.ids['coke']}": "2",
            "version": "2", "reason": "More rice",
        }, follow_redirects=False)
        self.assertTrue(r.headers["location"].startswith("/admin/orders/1/edit?ok="), r.headers["location"])
        # Cancelled order vanishes from active board; recent row shows Not billed and no receipt link.
        admin.post("/admin/orders/1/status", data={"new_status": "cancelled", "version": "3"}, follow_redirects=False)
        board = admin.get("/admin/orders").text
        self.assertIn("Not billed", board)
        self.assertNotIn('href="/admin/orders/1/receipt" target="_blank" rel="noopener">Print receipt', board)
        self.assertIn("Cancelled", board)
        self.assertEqual(admin.get("/admin/orders/1/receipt", follow_redirects=False).status_code, 404)
        self.assertEqual(alice.get("/orders/1/receipt", follow_redirects=False).status_code, 404)

    def test_notification_read_state_is_per_staff(self):
        helpers.seed_staff(
            self.app, "staff@example.com", ["orders:view"], role_name="OrdersViewer",
        )
        admin = self.admin()
        staff = self.client()
        helpers.login_admin(staff, username="staff@example.com")
        alice = self.scan()
        placed = alice.post(
            "/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})},
            follow_redirects=False,
        )
        self.assertEqual(placed.status_code, 303)
        self.assertEqual(admin.get("/admin/orders/live").json()["unread_count"], 1)
        self.assertEqual(staff.get("/admin/orders/live").json()["unread_count"], 1)

        self.assertEqual(staff.post("/admin/notifications/read").status_code, 204)
        self.assertEqual(staff.get("/admin/orders/live").json()["unread_count"], 0)
        self.assertEqual(admin.get("/admin/orders/live").json()["unread_count"], 1)

        self.assertEqual(admin.post("/admin/notifications/read").status_code, 204)
        self.assertEqual(admin.get("/admin/orders/live").json()["unread_count"], 0)

    def test_tables_qr_reset_rotate_and_sitting_handover(self):
        admin = self.admin()
        r = admin.post("/admin/tables", data={"name": "Table 2"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        r = admin.post("/admin/tables", data={"name": "Table 2"}, follow_redirects=False)
        self.assertIn("err=", r.headers["location"])

        alice = self.scan()
        sara = self.scan()
        alice.post("/orders", data={"cart": json.dumps({str(self.ids["biryani"]): 1, str(self.ids["coke"]): 1})}, follow_redirects=False)
        self.assertEqual(sara.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False).status_code, 403)
        self.assertIn("Orderer locked", admin.get("/admin/tables").text)

        r = admin.post(f"/admin/tables/{self.ids['table_id']}/reset-orderer", data={"return_to": "https://evil.com"}, follow_redirects=False)
        self.assertTrue(r.headers["location"].startswith("/admin/tables"))
        self.assertNotIn("evil.com", r.headers["location"])
        r = sara.get("/orders")
        self.assertIn("Biryani", r.text)

        tables_page = admin.get("/admin/tables").text
        self.assertIn("Close table (1 unserved)", tables_page)
        r = admin.post(f"/admin/tables/{self.ids['table_id']}/close", data={"return_to": "/admin/orders"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/admin/orders?err="))
        self.assertIn("have+not+been+served", r.headers["location"])
        self.assertIn("%231", r.headers["location"])
        self.assertEqual(alice.get("/orders").status_code, 200)

        admin.post("/admin/orders/1/status", data={"new_status": "served"}, follow_redirects=False)
        with self.app.state.database.new_session() as s:
            from app.backend.services import TableService
            t = TableService(s).list_tables()[0]
            self.assertEqual(t.active_total_cents, 29000)
            self.assertEqual(t.generation, 1)
        r = admin.post(f"/admin/tables/{self.ids['table_id']}/close", data={"return_to": "/admin/orders"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers["location"].startswith("/admin/orders"))
        with self.app.state.database.new_session() as s:
            from app.backend.services import TableService
            t = TableService(s).list_tables()[0]
            self.assertEqual(t.generation, 2)
            self.assertEqual(t.active_total_cents, 0)
            self.assertFalse(t.orderer_locked)
            token_after_close = t.qr_token

        # stale table action from sitting 1 is rejected after the table moved to sitting 2
        r = admin.post(f"/admin/tables/{self.ids['table_id']}/close",
                       data={"return_to": "/admin/orders", "generation": "1"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("changed in another window", unquote_plus(r.headers["location"]))
        r = admin.post(f"/admin/tables/{self.ids['table_id']}/rotate-qr",
                       data={"generation": "1"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=", r.headers["location"])
        with self.app.state.database.new_session() as s:
            from app.backend.services import TableService
            t = TableService(s).list_tables()[0]
            self.assertEqual((t.generation, t.qr_token), (2, token_after_close))

        for old in (alice, sara):
            self.assertEqual(old.get("/orders", follow_redirects=False).status_code, 403)
            self.assertEqual(old.get("/menu", follow_redirects=False).status_code, 403)
            self.assertEqual(old.post("/orders", data={"cart": json.dumps({str(self.ids["coke"]): 1})}, follow_redirects=False).status_code, 403)
            self.assertEqual(old.get("/", follow_redirects=False).status_code, 200)

        bob = self.scan()
        r = bob.get("/orders", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/menu?info=", r.headers["location"])
        self.assertIn("No orders yet for this table", bob.get("/orders").text)
        r = bob.post("/orders", data={"cart": json.dumps({str(self.ids["paneer"]): 1})}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        orders_page = bob.get("/orders").text
        self.assertNotIn("Biryani", orders_page)
        self.assertIn("220.00", orders_page)

        r = admin.post(f"/admin/tables/{self.ids['table_id']}/rotate-qr",
                       data={"generation": "2"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.client().get(f"/t/{self.ids['qr_token']}", follow_redirects=False).status_code, 404)
        with self.app.state.database.new_session() as s:
            from app.backend.services import TableService
            new_token = TableService(s).list_tables()[0].qr_token
        self.assertNotEqual(new_token, self.ids["qr_token"])
        self.assertEqual(self.client().get(f"/t/{new_token}", follow_redirects=False).status_code, 303)

    def test_secure_cookie_follows_request_scheme(self):
        with tempfile.TemporaryDirectory() as other:
            app, _ = helpers.make_app(other, public_base_url="")
            ids = helpers.seed_menu_and_table(app)
            phone = helpers.test_client(app)
            https_client = helpers.test_client(app, base_url="https://secure.example.com")
            try:
                # plain http request must not receive Secure cookie
                r = phone.get(f"/t/{ids['qr_token']}", follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                self.assertNotIn("secure", r.headers["set-cookie"].lower())
                # https request gets Secure cookie
                r = https_client.get(f"/t/{ids['qr_token']}", follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                self.assertIn("secure", r.headers["set-cookie"].lower())
                r = https_client.post("/admin/login", data={"username": "admin", "password": "s3cretpass"}, follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                self.assertIn("secure", r.headers["set-cookie"].lower())
            finally:
                phone.close()
                https_client.close()
                app.state.database.dispose()

    def test_confirm_strings_are_not_inline_js(self):
        admin = self.admin()
        admin.post("/admin/tables", data={"name": "x');alert(1);//"}, follow_redirects=False)
        html = admin.get("/admin/tables").text
        self.assertNotIn("onsubmit=", html)
        self.assertNotIn("window.confirm", html)
        self.assertIn('id="confirm-dialog"', html)
        self.assertIn('src="/static/confirm.js"', html)
        self.assertIn('data-confirm="Close x&#39;);alert(1);//', html)
        admin.post("/admin/categories", data={"name": "Bad');alert(2);//", "is_active": "on"}, follow_redirects=False)
        admin.post("/admin/items", data={
            "category_id": str(self.ids["main_id"]), "name": "Bad');alert(3);//",
            "price": "10.00", "is_available": "on",
        }, follow_redirects=False)
        menu_html = admin.get("/admin/menu").text
        self.assertNotIn("onsubmit=", menu_html)
        self.assertIn("data-confirm=", menu_html)
        self.assertIn("Bad&#39;);alert(2);//", menu_html)
        self.assertIn("Bad&#39;);alert(3);//", menu_html)

    def test_qr_sheet_url_and_currency_settings(self):
        with tempfile.TemporaryDirectory() as other:
            app, _ = helpers.make_app(other, public_base_url="http://192.168.1.50:8000/")
            ids = helpers.seed_menu_and_table(app)
            c = helpers.test_client(app)
            try:
                helpers.login_admin(c)
                r = c.get("/admin/tables/qr")
                self.assertEqual(r.status_code, 200)
                url = f"http://192.168.1.50:8000/t/{ids['qr_token']}"
                self.assertIn(url, r.text)
                self.assertNotIn("//t/", r.text)
                svgs = re.findall(r"<svg\b.*?</svg>", r.text, flags=re.S)
                self.assertTrue(svgs)
                for svg in svgs:
                    ET.fromstring(svg)
                self.assertNotIn("PUBLIC_BASE_URL", c.get("/admin/tables").text)
                settings_html = c.get("/admin/settings").text
                self.assertNotIn("Server address for QR links", settings_html)
                self.assertNotIn('name="public_base_url"', settings_html)

                # default INR currency then change from admin settings
                alice = helpers.test_client(app)
                helpers.scan_table(alice, ids["qr_token"])
                self.assertIn("₹", alice.get("/menu").text)
                r = c.post("/admin/settings", data={"currency_code": "usd", "currency_symbol": "$"}, follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                self.assertIn("$", alice.get("/menu").text)
                self.assertNotIn("₹", alice.get("/menu").text)
                r = c.post("/admin/settings", data={"currency_code": "INR", "currency_symbol": "₹"}, follow_redirects=False)
                self.assertEqual(r.status_code, 303)
                self.assertIn("₹", alice.get("/menu").text)
                alice.close()
            finally:
                c.close()
                app.state.database.dispose()

        with tempfile.TemporaryDirectory() as empty_dir:
            app3, _ = helpers.make_app(empty_dir, public_base_url="")
            ids3 = helpers.seed_menu_and_table(app3)
            c3 = helpers.test_client(app3)
            try:
                helpers.login_admin(c3)
                r = c3.get("/admin/tables/qr")
                self.assertIn(f"http://testserver/t/{ids3['qr_token']}", r.text)
                self.assertIn("PUBLIC_BASE_URL", c3.get("/admin/tables").text)
            finally:
                c3.close()
                app3.state.database.dispose()


if __name__ == "__main__":
    unittest.main()
