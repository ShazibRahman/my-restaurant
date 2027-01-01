import json
import tempfile
import unittest

from fastapi.testclient import TestClient

import tests.helpers as helpers
from app.backend.config.rate_limit import RateLimitConfig
from app.backend.security import RateLimitPolicy


class RateLimitAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.config = RateLimitConfig(
            customer_menu=RateLimitPolicy("customer_menu", 2, 60),
            order_place_session=RateLimitPolicy("order_place_session", 1, 60),
            order_place_table=RateLimitPolicy("order_place_table", 2, 60),
            order_modify_session=RateLimitPolicy("order_modify_session", 1, 60),
            order_modify_table=RateLimitPolicy("order_modify_table", 2, 60),
            staff_requests=RateLimitPolicy("staff_requests", 2, 60),
            super_admin_requests=RateLimitPolicy("super_admin_requests", 6, 60),
            invalid_qr=RateLimitPolicy("invalid_qr", 2, 60),
        )
        self.app, self.root = helpers.make_app(self.tmp.name, rate_limit_config=self.config)
        self.ids = helpers.seed_menu_and_table(self.app)
        self._clients = []

    def tearDown(self):
        for client in self._clients:
            client.close()
        self.app.state.database.dispose()
        self.tmp.cleanup()

    def client(self):
        client = helpers.test_client(self.app)
        self._clients.append(client)
        return client

    def scan(self):
        client = self.client()
        helpers.scan_table(client, self.ids["qr_token"])
        return client

    def admin(self):
        client = self.client()
        helpers.login_admin(client)
        return client

    def test_customer_menu_limit_is_per_session_on_shared_ip(self):
        alice = self.scan()
        bob = self.scan()
        for _ in range(2):
            self.assertEqual(alice.get("/menu").status_code, 200)
        blocked = alice.get("/menu")
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("Too many requests", blocked.text)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)
        # Bob shares the same testclient IP but has an independent session bucket.
        self.assertEqual(bob.get("/menu").status_code, 200)

    def test_order_placement_uses_atomic_session_and_table_limits(self):
        cart = json.dumps({str(self.ids["biryani"]): 1})
        alice = self.scan()
        self.assertEqual(
            alice.post("/orders", data={"cart": cart}, follow_redirects=False).status_code,
            303,
        )
        blocked = alice.post("/orders", data={"cart": cart}, follow_redirects=False)
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)

        admin = self.admin()
        self.assertEqual(
            admin.post(
                f"/admin/tables/{self.ids['table_id']}/reset-orderer",
                data={"return_to": "/admin/orders"},
                follow_redirects=False,
            ).status_code,
            303,
        )
        bob = self.scan()
        self.assertEqual(
            bob.post("/orders", data={"cart": cart}, follow_redirects=False).status_code,
            303,
        )

        self.assertEqual(
            admin.post(
                f"/admin/tables/{self.ids['table_id']}/reset-orderer",
                data={"return_to": "/admin/orders"},
                follow_redirects=False,
            ).status_code,
            303,
        )
        carol = self.scan()
        blocked = carol.post("/orders", data={"cart": cart}, follow_redirects=False)
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)

    def test_different_tables_have_independent_table_sitting_limits(self):
        from app.backend.schemas import TableIn
        from app.backend.services import TableService

        self.app.state.rate_limit_config.order_place_table = RateLimitPolicy(
            "order_place_table", 1, 60
        )
        with self.app.state.database.new_session() as session:
            TableService(session).create_table(TableIn(name="Table 2"))
        with self.app.state.database.new_session() as session:
            table2 = next(t for t in TableService(session).list_tables() if t.name == "Table 2")
        cart = json.dumps({str(self.ids["biryani"]): 1})
        table1_client = self.scan()
        self.assertEqual(
            table1_client.post("/orders", data={"cart": cart}, follow_redirects=False).status_code,
            303,
        )
        table2_client = self.client()
        helpers.scan_table(table2_client, table2.qr_token)
        self.assertEqual(
            table2_client.post("/orders", data={"cart": cart}, follow_redirects=False).status_code,
            303,
        )

    def test_order_modifications_apply_session_limit_to_both_routes(self):
        alice = self.scan()
        cart = json.dumps({str(self.ids["biryani"]): 1, str(self.ids["coke"]): 1})
        self.assertEqual(
            alice.post("/orders", data={"cart": cart}, follow_redirects=False).status_code,
            303,
        )
        updated = alice.post(
            "/orders/1/items",
            data={f"item_{self.ids['coke']}": "2", "version": "1"},
            follow_redirects=False,
        )
        self.assertEqual(updated.status_code, 303)
        self.assertNotIn("err=", updated.headers["location"])

        blocked = alice.post(
            "/orders/1/items",
            data={f"item_{self.ids['coke']}": "1", "version": "2"},
            follow_redirects=False,
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)
        deleted = alice.post(
            f"/orders/1/items/{self.ids['coke']}/delete",
            data={"version": "2"},
            follow_redirects=False,
        )
        self.assertEqual(deleted.status_code, 429)
        self.assertIn("retry-after", deleted.headers)

    def test_staff_and_super_admin_limits_are_independent(self):
        helpers.seed_staff(
            self.app, "staff1@example.com", ["orders:view"], role_name="Orders viewer"
        )
        helpers.seed_staff(
            self.app, "staff2@example.com", ["orders:view"], role_name="Orders viewer"
        )
        staff1 = self.client()
        helpers.login_admin(staff1, username="staff1@example.com")
        for _ in range(2):
            self.assertEqual(staff1.get("/admin/orders").status_code, 200)
        blocked = staff1.get("/admin/orders")
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)

        staff2 = self.client()
        helpers.login_admin(staff2, username="staff2@example.com")
        self.assertEqual(staff2.get("/admin/orders").status_code, 200)

        admin = self.admin()
        for _ in range(6):
            self.assertEqual(admin.get("/admin/orders").status_code, 200)
        blocked_admin = admin.get("/admin/orders")
        self.assertEqual(blocked_admin.status_code, 429)
        self.assertGreater(int(blocked_admin.headers["retry-after"]), 0)
        self.assertEqual(staff2.get("/admin/orders").status_code, 200)

    def test_invalid_qr_limit_is_per_ip_and_valid_scans_do_not_count(self):
        client = self.client()
        helpers.scan_table(client, self.ids["qr_token"])
        helpers.scan_table(client, self.ids["qr_token"])
        self.assertEqual(client.get("/t/not-a-token-1").status_code, 404)
        self.assertEqual(client.get("/t/not-a-token-2").status_code, 404)
        blocked = client.get("/t/not-a-token-3")
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)

    def test_login_throttle_adds_retry_after_and_ignores_successes(self):
        client = self.client()
        for index in range(4):
            self.assertEqual(
                client.post(
                    "/admin/login",
                    data={"username": "admin", "password": f"wrong{index}"},
                    follow_redirects=False,
                ).status_code,
                401,
            )
        self.assertEqual(
            client.post(
                "/admin/login",
                data={"username": "admin", "password": "s3cretpass"},
                follow_redirects=False,
            ).status_code,
            303,
        )
        for index in range(4):
            self.assertEqual(
                client.post(
                    "/admin/login",
                    data={"username": "admin", "password": f"wrong-again{index}"},
                    follow_redirects=False,
                ).status_code,
                401,
            )
        self.assertEqual(
            client.post(
                "/admin/login",
                data={"username": "admin", "password": "fifth-failure"},
                follow_redirects=False,
            ).status_code,
            401,
        )
        blocked = client.post(
            "/admin/login",
            data={"username": "admin", "password": "s3cretpass"},
            follow_redirects=False,
        )
        self.assertEqual(blocked.status_code, 429)
        self.assertGreater(int(blocked.headers["retry-after"]), 0)


if __name__ == "__main__":
    unittest.main()
