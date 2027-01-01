import os
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import tests.helpers as helpers
from app.backend import models
from app.backend.config.admin import AdminConfig
from app.backend.security import BotBlocker, CookieService, RequestLimiter
from app.main import create_app


class AdminAuthAppTests(unittest.TestCase):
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

    def client(self):
        c = helpers.test_client(self.app)
        self._clients.append(c)
        return c

    def login(self, client, username="admin", password="s3cretpass"):
        return client.post("/admin/login", data={"username": username, "password": password},
                           follow_redirects=False)

    def test_admin_password_stored_as_argon2id_hash_and_legacy_cookie_rejected(self):
        with self.app.state.database.new_session() as s:
            users = s.query(models.AdminUser).all()
            self.assertEqual(len(users), 1)
            self.assertEqual(users[0].username, "admin")
            self.assertTrue(users[0].password_hash.startswith("$argon2id$"))
            self.assertNotIn("s3cretpass", users[0].password_hash)

        c = self.client()
        legacy = CookieService.make_cookie({}, helpers.SECRET, "adm", 3600)
        c.cookies.set(CookieService.ADMIN_COOKIE_NAME, legacy)
        r = c.get("/admin/orders", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/admin/login")

        self.assertEqual(self.login(c, username="nobody", password="s3cretpass").status_code, 401)
        self.assertEqual(self.login(c, username="admin", password="wrongpass").status_code, 401)
        r = self.login(c)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/admin/orders")
        self.assertEqual(c.get("/admin/orders").status_code, 200)

    def test_failed_login_preserves_username(self):
        c = self.client()
        r = self.login(c, username="admin", password="wrongpass")
        self.assertEqual(r.status_code, 401)
        self.assertIn('value="admin"', r.text)
        self.assertIn('aria-invalid="true"', r.text)
        self.assertIn('aria-describedby="login-error"', r.text)
        self.assertIn('id="login-error"', r.text)

    def test_bot_blocker_exempts_static_and_uploads(self):
        self.app.state.bot_blocker = BotBlocker(threshold=2, window_seconds=60, ban_seconds=120)
        (self.root / "uploads" / "probe.png").write_bytes(b"png")
        c = self.client()
        self.assertEqual(c.get("/nope-1").status_code, 404)
        blocked = c.get("/nope-2")
        self.assertEqual(blocked.status_code, 429)
        self.assertIn("retry-after", blocked.headers)
        for path in ("/static/style.css", "/static/money.js", "/uploads/probe.png"):
            with self.subTest(path=path):
                self.assertEqual(c.get(path).status_code, 200)
        self.assertEqual(c.get("/uploads/missing.png").status_code, 404)
        self.assertEqual(c.get("/nope-3").status_code, 429)

    def test_no_store_on_dynamic_responses_and_static_cache_headers(self):
        c = self.client()
        self.assertEqual(c.get("/admin/orders", follow_redirects=False).headers.get("cache-control"), "no-store")
        unauthorized = c.post("/admin/orders/1/status", data={"new_status": "preparing"}, follow_redirects=False)
        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(unauthorized.headers.get("cache-control"), "no-store")
        blocked = c.post("/admin/login", data={}, headers={"origin": "https://evil.example"}, follow_redirects=False)
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(blocked.headers.get("cache-control"), "no-store")
        self.assertEqual(c.get("/does-not-exist").headers.get("cache-control"), "no-store")
        self.assertEqual(self.login(c).status_code, 303)
        for path in ("/admin/orders", "/admin/orders/live"):
            with self.subTest(path=path):
                r = c.get(path)
                self.assertEqual(r.status_code, 200)
                self.assertEqual(r.headers.get("cache-control"), "no-store")
        for path in ("/static/style.css", "/static/money.js"):
            with self.subTest(path=path):
                self.assertEqual(c.get(path).headers.get("cache-control"), "no-cache")
        (self.root / "uploads" / "cache-probe.png").write_bytes(b"png")
        self.assertIsNone(c.get("/uploads/cache-probe.png").headers.get("cache-control"))

    def test_invalid_path_id_returns_styled_error_page_without_echo(self):
        c = self.client()
        self.assertEqual(self.login(c).status_code, 303)
        r = c.get("/admin/orders/1%20OR%201=1/edit")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.headers["content-type"].split(";")[0], "text/html")
        self.assertIn("We couldn't do that", r.text)
        self.assertIn("Invalid request", r.text)
        self.assertNotIn("int_parsing", r.text)
        self.assertNotIn("1 OR 1=1", r.text)

    def test_admin_error_page_recovery_scope_and_db_free_rendering(self):
        anonymous = self.client()
        customer_error = anonymous.get("/does-not-exist")
        self.assertEqual(customer_error.status_code, 404)
        self.assertIn("Back to start", customer_error.text)
        self.assertIn('href="/"', customer_error.text)
        self.assertNotIn("/admin", customer_error.text)

        staff = self.client()
        self.assertEqual(self.login(staff).status_code, 303)
        admin_error = staff.get("/admin/definitely-not-a-route")
        self.assertEqual(admin_error.status_code, 404)
        self.assertIn("Back to admin", admin_error.text)
        self.assertIn('href="/admin"', admin_error.text)
        self.assertNotIn("Back to start", admin_error.text)

        with mock.patch.object(
            self.app.state.database, "new_session", side_effect=AssertionError("no db"),
        ):
            db_free_customer = anonymous.get("/db-free-error-probe")
            self.assertEqual(db_free_customer.status_code, 404)
            self.assertIn("Back to start", db_free_customer.text)
            db_free_admin = staff.get("/admin/db-free-error-probe")
            self.assertEqual(db_free_admin.status_code, 404)
            self.assertIn("Back to admin", db_free_admin.text)

        staff_ids = helpers.seed_staff(
            self.app, "rootless@example.com", ["orders:view"], role_name="Rootless",
        )
        rootless = self.client()
        self.assertEqual(
            self.login(rootless, username="rootless@example.com").status_code, 303,
        )
        from app.backend.database import immediate_begin
        from app.backend.repositories import RolePermissionRepository
        with self.app.state.database.new_session() as session:
            with immediate_begin(session):
                RolePermissionRepository(session).replace_for_role(staff_ids["role_id"], [])
        root_error = rootless.get("/admin")
        self.assertEqual(root_error.status_code, 403)
        self.assertIn("Back to admin", root_error.text)
        self.assertIn('href="/admin/login"', root_error.text)
        self.assertNotIn('href="/admin"', root_error.text)
        sign_in_page = rootless.get("/admin/login")
        self.assertEqual(sign_in_page.status_code, 403)
        self.assertIn("Sign out of rootless@example.com", sign_in_page.text)

    def test_login_throttle_locks_account(self):
        c = self.client()
        for i in range(5):
            r = self.login(c, username="admin", password=f"wrongpass{i}")
            self.assertEqual(r.status_code, 401, i)
        r = self.login(c, username="admin", password="s3cretpass")
        self.assertEqual(r.status_code, 429)
        self.assertIn("Too many attempts", r.text)
        self.assertIsNone(c.cookies.get(CookieService.ADMIN_COOKIE_NAME))

    def test_change_password_and_logout_all_invalidate_other_sessions(self):
        c1 = self.client()
        self.assertEqual(self.login(c1).status_code, 303)
        c2 = self.client()
        c2.cookies.set(CookieService.ADMIN_COOKIE_NAME, c1.cookies.get(CookieService.ADMIN_COOKIE_NAME))
        self.assertEqual(c2.get("/admin/orders").status_code, 200)

        # wrong current password is rejected
        r = c1.post("/admin/settings/password", data={
            "current_password": "nope", "new_password": "newpassword1", "confirm_password": "newpassword1",
        }, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("err=", r.headers["location"])

        r = c1.post("/admin/settings/password", data={
            "current_password": "s3cretpass", "new_password": "newpassword1", "confirm_password": "newpassword1",
        }, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertNotIn("err=", r.headers["location"])
        # current session remains signed in with reissued cookie; other session is invalidated
        self.assertEqual(c1.get("/admin/orders").status_code, 200)
        r = c2.get("/admin/orders", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/admin/login")
        self.assertEqual(self.login(self.client(), password="s3cretpass").status_code, 401)
        self.assertEqual(self.login(self.client(), password="newpassword1").status_code, 303)

        # sign out all devices invalidates every session including current
        c3 = self.client()
        self.assertEqual(self.login(c3, password="newpassword1").status_code, 303)
        c4 = self.client()
        c4.cookies.set(CookieService.ADMIN_COOKIE_NAME, c3.cookies.get(CookieService.ADMIN_COOKIE_NAME))
        r = c3.post("/admin/logout-all", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/admin/login")
        self.assertEqual(c3.get("/admin/orders", follow_redirects=False).status_code, 303)
        self.assertEqual(c4.get("/admin/orders", follow_redirects=False).status_code, 303)

    def test_logout_all_is_account_scoped_and_copy_matches(self):
        c1 = self.client()
        self.assertEqual(self.login(c1).status_code, 303)
        page = c1.get("/admin/settings").text
        self.assertIn("Sign out of this account", page)
        self.assertIn("Other staff accounts stay signed in", page)
        self.assertNotIn("every signed-in admin browser session", page)
        helpers.seed_staff(self.app, "staff@example.com", ["orders:view"], role_name="Scoped")
        staff = self.client()
        self.assertEqual(self.login(staff, username="staff@example.com").status_code, 303)
        self.assertEqual(staff.get("/admin/orders").status_code, 200)
        self.assertEqual(c1.post("/admin/logout-all", follow_redirects=False).status_code, 303)
        self.assertEqual(staff.get("/admin/orders").status_code, 200)
        self.assertEqual(c1.get("/admin/orders", follow_redirects=False).status_code, 303)

    def test_logout_revokes_session_server_side(self):
        c1 = self.client()
        self.assertEqual(self.login(c1).status_code, 303)
        stolen = self.client()
        stolen.cookies.set(CookieService.ADMIN_COOKIE_NAME, c1.cookies.get(CookieService.ADMIN_COOKIE_NAME))
        self.assertEqual(stolen.get("/admin/orders").status_code, 200)

        r = c1.post("/admin/logout", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/admin/login")
        self.assertEqual(stolen.get("/admin/orders", follow_redirects=False).status_code, 303)
        self.assertEqual(stolen.get("/admin/orders", follow_redirects=False).headers["location"], "/admin/login")
        self.assertEqual(self.client().post("/admin/logout", follow_redirects=False).status_code, 303)

    def test_single_admin_login_invalidates_previous_session(self):
        c1, c2 = self.client(), self.client()
        self.assertEqual(self.login(c1).status_code, 303)
        self.assertEqual(c1.get("/admin/orders").status_code, 200)
        # failed attempt must not invalidate the active session
        self.assertEqual(self.login(c2, password="wrongpass").status_code, 401)
        self.assertEqual(c1.get("/admin/orders").status_code, 200)
        # successful login on another device signs out the first
        self.assertEqual(self.login(c2).status_code, 303)
        self.assertEqual(c2.get("/admin/orders").status_code, 200)
        r = c1.get("/admin/orders", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/admin/login")

    def test_login_rejects_oversized_credentials_before_throttling_or_hashing(self):
        c = self.client()
        r = c.post("/admin/login", data={
            "username": "x" * 200_000, "password": "y" * 200_000,
        }, follow_redirects=False)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(len(self.app.state.login_throttle._store), 0)

    def test_csrf_missing_origin_and_referer_blocked_but_referer_allowed(self):
        c = TestClient(self.app)
        try:
            data = {"username": "admin", "password": "s3cretpass"}
            missing = c.post("/admin/login", data=data, follow_redirects=False)
            self.assertEqual(missing.status_code, 403)
            referer = c.post(
                "/admin/login", data=data,
                headers={"Referer": "http://testserver/menu"}, follow_redirects=False,
            )
            self.assertEqual(referer.status_code, 303)
        finally:
            c.close()

    def test_cross_origin_post_blocked(self):
        c = self.client()
        r = c.post("/admin/login", data={"username": "admin", "password": "s3cretpass"},
                   headers={"Origin": "https://evil.example"}, follow_redirects=False)
        self.assertEqual(r.status_code, 403)
        r = c.post("/admin/login", data={"username": "admin", "password": "s3cretpass"},
                   headers={"Origin": "http://testserver"}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)

    def test_cross_origin_post_allows_public_base_url_host(self):
        with tempfile.TemporaryDirectory() as tmp:
            app, _ = helpers.make_app(tmp, public_base_url="https://restaurant.example.com")
            client = helpers.test_client(app)
            try:
                r = client.post(
                    "/admin/login", data={"username": "admin", "password": "s3cretpass"},
                    headers={"Origin": "https://restaurant.example.com"}, follow_redirects=False,
                )
                self.assertEqual(r.status_code, 303)
                self.assertIn("secure", r.headers["set-cookie"].lower())
                # Same host with a different scheme is rejected.
                wrong_scheme = client.post(
                    "/admin/login", data={"username": "admin", "password": "s3cretpass"},
                    headers={"Origin": "http://restaurant.example.com"}, follow_redirects=False,
                )
                self.assertEqual(wrong_scheme.status_code, 403)
                r = client.post(
                    "/admin/login", data={"username": "admin", "password": "s3cretpass"},
                    headers={"Origin": "https://evil.example"}, follow_redirects=False,
                )
                self.assertEqual(r.status_code, 403)
            finally:
                client.close()
                app.state.database.dispose()

    def test_request_limiter_429_and_static_skipped(self):
        self.app.state.request_limiter = RequestLimiter(limit=3, write_limit=2, window_seconds=60)
        c = self.client()
        for _ in range(3):
            self.assertEqual(c.get("/admin/login").status_code, 200)
        r = c.get("/admin/login")
        self.assertEqual(r.status_code, 429)
        self.assertIn("Too many requests", r.text)
        self.assertIn("retry-after", {k.lower() for k in r.headers.keys()})

        self.app.state.request_limiter = RequestLimiter(limit=100, write_limit=2, window_seconds=60)
        for _ in range(2):
            self.assertEqual(self.login(c, password="wrongpass").status_code, 401)
        self.assertEqual(self.login(c, password="wrongpass").status_code, 429)

        self.app.state.request_limiter = RequestLimiter(limit=1, write_limit=1, window_seconds=60)
        for _ in range(3):
            self.assertEqual(c.get("/static/style.css").status_code, 200)

    def test_security_headers_present(self):
        r = self.client().get("/")
        self.assertEqual(r.headers.get("x-content-type-options"), "nosniff")
        self.assertEqual(r.headers.get("x-frame-options"), "DENY")
        self.assertEqual(r.headers.get("referrer-policy"), "same-origin")
        self.assertEqual(
            r.headers.get("strict-transport-security"),
            "max-age=31536000; includeSubDomains",
        )
        csp = r.headers.get("content-security-policy", "")
        self.assertIn("default-src 'self'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("script-src 'self' 'unsafe-inline'", csp)

    def test_settings_change_visible_across_worker_instances(self):
        with tempfile.TemporaryDirectory() as other:
            db_file = str(Path(other) / "restaurant.db")
            uploads = Path(other) / "uploads"
            app_a = create_app(db_path=db_file, upload_dir=uploads, admin_password="s3cretpass",
                               admin_username="admin", admin_path="/admin", secret_key=helpers.SECRET,
                               public_base_url="http://testserver")
            app_b = create_app(db_path=db_file, upload_dir=uploads, admin_password="s3cretpass",
                               admin_username="admin", admin_path="/admin", secret_key=helpers.SECRET,
                               public_base_url="http://testserver")
            try:
                with app_a.state.database.new_session() as s:
                    from app.backend.services import MenuService, TableService
                    from app.backend.schemas import TableIn
                    t_id = TableService(s).create_table(TableIn(name="Table 1"))
                    token = TableService(s).get_current(t_id, 1).qr_token
                customer = helpers.test_client(app_b)
                admin = helpers.test_client(app_a)
                try:
                    helpers.scan_table(customer, token)
                    self.assertIn("₹", customer.get("/menu").text)  # warms any cache on worker B
                    helpers.login_admin(admin)
                    r = admin.post("/admin/settings", data={
                        "currency_code": "USD", "currency_symbol": "$",
                    }, follow_redirects=False)
                    self.assertEqual(r.status_code, 303)
                    # worker B must see the updated currency immediately (no stale in-process cache)
                    self.assertIn("$", customer.get("/menu").text)
                    self.assertNotIn("₹", customer.get("/menu").text)
                finally:
                    customer.close()
                    admin.close()
            finally:
                app_a.state.database.dispose()
                app_b.state.database.dispose()

    def test_short_secret_key_rejected(self):
        with tempfile.TemporaryDirectory() as other:
            kwargs = dict(
                db_path=Path(other) / "restaurant.db", upload_dir=Path(other) / "uploads",
                admin_password="s3cretpass", admin_username="admin", admin_path="/admin",
                public_base_url="",
            )
            with self.assertRaises(RuntimeError):
                create_app(**kwargs, secret_key=b"short")
            saved = os.environ.pop("SECRET_KEY", None)
            try:
                os.environ["SECRET_KEY"] = "short"
                with self.assertRaises(RuntimeError):
                    create_app(**kwargs)
                os.environ["SECRET_KEY"] = "   "
                blank_app = create_app(**kwargs)
                blank_app.state.database.dispose()
                os.environ["SECRET_KEY"] = "x" * 32
                app = create_app(**kwargs)
                app.state.database.dispose()
            finally:
                if saved is None:
                    os.environ.pop("SECRET_KEY", None)
                else:
                    os.environ["SECRET_KEY"] = saved

    def test_password_reset_updates_existing_custom_username_admin(self):
        with tempfile.TemporaryDirectory() as other:
            db_file = str(Path(other) / "restaurant.db")
            uploads = Path(other) / "uploads"
            app1 = create_app(db_path=db_file, upload_dir=uploads, admin_password="oldpass123",
                              admin_username="owner", admin_path="/admin", secret_key=helpers.SECRET,
                              public_base_url="http://testserver")
            app1.state.database.dispose()
            reset_admin = AdminConfig("owner", "newpass123", "/admin", True)
            with mock.patch("app.main.AdminConfig.from_env", return_value=reset_admin):
                app2 = create_app(db_path=db_file, upload_dir=uploads, admin_path="/admin",
                                  secret_key=helpers.SECRET, public_base_url="http://testserver")
            try:
                with app2.state.database.new_session() as s:
                    self.assertEqual([u.username for u in s.query(models.AdminUser).all()], ["owner"])
                c = helpers.test_client(app2)
                try:
                    self.assertEqual(self.login(c, username="owner", password="oldpass123").status_code, 401)
                    self.assertEqual(self.login(c, username="admin", password="newpass123").status_code, 401)
                    self.assertEqual(self.login(c, username="owner", password="newpass123").status_code, 303)
                finally:
                    c.close()
            finally:
                app2.state.database.dispose()

    def test_concurrent_secret_key_initialization_is_atomic(self):
        from app.backend.config.secret import load_or_create_secret
        with tempfile.TemporaryDirectory() as other:
            key_path = Path(other) / "secret.key"
            results = []
            errors = []
            lock = threading.Lock()
            barrier = threading.Barrier(6)

            def worker():
                barrier.wait(timeout=5)
                try:
                    key = load_or_create_secret(str(Path(other) / "restaurant.db"))
                    with lock:
                        results.append(key)
                except Exception as exc:
                    with lock:
                        errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)
                self.assertFalse(t.is_alive())
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 6)
            self.assertEqual(len(set(results)), 1)
            self.assertEqual(len(results[0]), 64)
            self.assertEqual(os.stat(key_path).st_mode & 0o777, 0o600)

    def test_invalid_persisted_admin_path_regenerates_on_startup(self):
        from app.backend.database import Database, immediate_begin
        from app.backend.repositories import SettingsRepository

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "restaurant.db"
            db = Database(db_path)
            try:
                db.init_schema()
                with db.new_session() as session:
                    with immediate_begin(session):
                        SettingsRepository(session).set("admin_path", "/staff/../admin")
            finally:
                db.dispose()
            uploads = Path(tmp) / "uploads"
            app1 = create_app(
                db_path=str(db_path), upload_dir=uploads, admin_password="s3cretpass",
                admin_username="admin", secret_key=helpers.SECRET, public_base_url="",
            )
            try:
                path = app1.state.admin_path
                self.assertRegex(path, r"^/staff-[A-Za-z0-9_-]{16,}$")
                self.assertEqual(
                    (Path(tmp) / "admin_path.txt").read_text(encoding="utf-8").strip(), path,
                )
                with app1.state.database.new_session() as session:
                    with session.begin():
                        row = SettingsRepository(session).get("admin_path")
                        self.assertEqual(row.value, path)
            finally:
                app1.state.database.dispose()
            app2 = create_app(
                db_path=str(db_path), upload_dir=uploads, admin_password="s3cretpass",
                admin_username="admin", secret_key=helpers.SECRET, public_base_url="",
            )
            try:
                self.assertEqual(app2.state.admin_path, path)
                from app.backend.services import AdminPathPolicy
                policy = AdminPathPolicy(None, uploads)
                with self.assertRaises(ValueError):
                    policy.resolve(env_path="/staff/../bad")
            finally:
                app2.state.database.dispose()

    def test_non_ascii_content_length_is_not_a_server_error(self):
        c = self.client()
        r = c.get("/", headers=[(b"content-length", "²".encode("utf-8"))])
        self.assertEqual(r.status_code, 200)

    def test_admin_reset_password_env_is_one_shot_per_password(self):
        saved = {k: os.environ.get(k) for k in ("ADMIN_RESET_PASSWORD", "ADMIN_PATH", "ADMIN_SECRET_PATH")}
        try:
            os.environ["ADMIN_RESET_PASSWORD"] = "1"
            os.environ.pop("ADMIN_PATH", None)
            os.environ.pop("ADMIN_SECRET_PATH", None)
            from app.backend.services import AdminAuthService

            with tempfile.TemporaryDirectory() as tmp:
                db_file = str(Path(tmp) / "restaurant.db")
                uploads = Path(tmp) / "uploads"
                kwargs = dict(
                    db_path=db_file, upload_dir=uploads, admin_password="OldOwner!2027",
                    admin_username="owner@example.test", admin_path="/admin",
                    secret_key=helpers.SECRET, public_base_url="",
                )
                app1 = create_app(**kwargs)
                try:
                    with app1.state.database.new_session() as session:
                        auth = AdminAuthService(session)
                        self.assertIsNotNone(auth.start_session("owner@example.test", "OldOwner!2027"))
                        user_id = auth.start_session("owner@example.test", "OldOwner!2027").id
                        changed = auth.change_password(
                            user_id, "OldOwner!2027", "NewOwner!2027",
                        )
                        version = changed.session_version
                    app2 = create_app(**kwargs)
                    try:
                        with app2.state.database.new_session() as session:
                            row = session.query(models.AdminUser).one()
                            self.assertTrue(helpers.PasswordHasher().verify(row.password_hash, "NewOwner!2027"))
                            self.assertFalse(helpers.PasswordHasher().verify(row.password_hash, "OldOwner!2027"))
                            self.assertEqual(row.session_version, version)
                        with app2.state.database.new_session() as check_session:
                            self.assertIsNone(
                                AdminAuthService(check_session).start_session(
                                    "owner@example.test", "OldOwner!2027"
                                )
                            )
                    finally:
                        app2.state.database.dispose()
                    # A different ADMIN_PASSWORD value with reset=1 consumes one new reset.
                    app3 = create_app(**{**kwargs, "admin_password": "ThirdOwner!2027"})
                    try:
                        with app3.state.database.new_session() as session:
                            row = session.query(models.AdminUser).one()
                            self.assertTrue(helpers.PasswordHasher().verify(row.password_hash, "ThirdOwner!2027"))
                    finally:
                        app3.state.database.dispose()
                finally:
                    app1.state.database.dispose()
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_admin_path_policy_reserves_actual_customer_route_prefixes(self):
        from app.backend.services import AdminPathPolicy, router_prefixes
        from app.web.routes import customer_routes

        prefixes = router_prefixes(customer_routes.router)
        self.assertTrue({"t", "menu", "orders"} <= prefixes)
        with tempfile.TemporaryDirectory() as tmp:
            policy = AdminPathPolicy(None, Path(tmp) / "uploads", reserved_prefixes=prefixes)
            for bad in (
                "/t/abc", "/menu/x", "/orders", "/static/panel", "/uploads/x", "/login/x",
                "/staff/../admin", "/staff/./admin", "/robots.txt", "/sitemap.xml",
            ):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    policy.normalize(bad)
            self.assertEqual(policy.normalize(" /custom-panel/ "), "/custom-panel")

    def test_random_admin_path_persists_and_landing_has_no_staff_link(self):
        saved_env = {k: os.environ.pop(k) for k in ("ADMIN_PATH", "ADMIN_SECRET_PATH") if k in os.environ}
        try:
            with tempfile.TemporaryDirectory() as other:
                db_file = str(Path(other) / "restaurant.db")
                uploads = Path(other) / "uploads"
                app1 = create_app(db_path=db_file, upload_dir=uploads, admin_password="s3cretpass",
                                  admin_username="admin", secret_key=helpers.SECRET, public_base_url="")
                try:
                    path = app1.state.admin_path
                    self.assertRegex(path, r"^/staff-[A-Za-z0-9_-]{16,}$")
                    note = Path(other) / "admin_path.txt"
                    self.assertTrue(note.exists())
                    self.assertEqual(os.stat(note).st_mode & 0o777, 0o600)
                    c = helpers.test_client(app1)
                    try:
                        self.assertEqual(c.get("/admin/login", follow_redirects=False).status_code, 404)
                        self.assertEqual(c.get(path + "/login").status_code, 200)
                        landing = c.get("/").text
                        self.assertNotIn("Staff sign in", landing)
                        self.assertNotIn(path, landing)
                    finally:
                        c.close()
                    app2 = create_app(db_path=db_file, upload_dir=uploads, admin_password="s3cretpass",
                                      admin_username="admin", secret_key=helpers.SECRET, public_base_url="")
                    try:
                        self.assertEqual(app2.state.admin_path, path)
                    finally:
                        app2.state.database.dispose()
                finally:
                    app1.state.database.dispose()
                custom = create_app(db_path=db_file, upload_dir=uploads, admin_password="s3cretpass",
                                    admin_username="admin", admin_path="/back-office-9x2k",
                                    secret_key=helpers.SECRET, public_base_url="")
                try:
                    self.assertEqual(custom.state.admin_path, "/back-office-9x2k")
                finally:
                    custom.state.database.dispose()
                for bad_path in ("bad path!!", "/static/panel", "/uploads/panel", "/admin2 menu"):
                    with self.assertRaises(ValueError):
                        create_app(db_path=db_file, upload_dir=uploads, admin_password="s3cretpass",
                                   admin_username="admin", admin_path=bad_path, secret_key=helpers.SECRET)
                # explicit path persists for later boots without env/admin_path
                persisted = create_app(db_path=db_file, upload_dir=uploads, admin_password="s3cretpass",
                                       admin_username="admin", secret_key=helpers.SECRET, public_base_url="")
                try:
                    self.assertEqual(persisted.state.admin_path, "/back-office-9x2k")
                finally:
                    persisted.state.database.dispose()
        finally:
            os.environ.update(saved_env)

    def test_bot_ban_logs_once_and_route_less_404_is_silent(self):
        self.app.state.bot_blocker = BotBlocker(threshold=3, window_seconds=300, ban_seconds=3600)
        c = self.client()
        with self.assertLogs("restaurant", level="INFO") as logs:
            self.assertEqual(c.get("/probe-alpha").status_code, 404)
            self.assertEqual(c.get("/probe-beta").status_code, 404)
            self.assertEqual(c.get("/probe-gamma").status_code, 429)
            self.assertEqual(c.get("/probe-delta").status_code, 429)
        output = "\n".join(logs.output)
        self.assertEqual(output.count("bot_blocked"), 1)
        self.assertIn("threshold=3", output)
        self.assertIn("window_seconds=300", output)
        self.assertIn("ban_seconds=3600", output)
        self.assertNotIn("http_error", output)

    def test_admin_path_is_sanitized_in_forbidden_and_route_logs(self):
        helpers.seed_staff(self.app, "staff@example.com", ["orders:view"], role_name="Viewer")
        staff = self.client()
        self.assertEqual(self.login(staff, username="staff@example.com").status_code, 303)
        with self.assertLogs("restaurant", level="WARNING") as logs:
            response = staff.post(
                "/admin/orders/1/status", data={"new_status": "preparing"},
                follow_redirects=False,
            )
        self.assertEqual(response.status_code, 403)
        output = "\n".join(logs.output)
        self.assertIn("forbidden", output)
        self.assertIn("user='staff@example.com'", output)
        self.assertIn("path='<admin>/orders/1/status'", output)
        self.assertNotIn("/admin/", output)

    def test_login_blocked_no_permissions_on_login_page_logs(self):
        from app.backend.database import immediate_begin
        from app.backend.repositories import RolePermissionRepository

        seeded = helpers.seed_staff(
            self.app, "empty@example.com", ["orders:view"], role_name="Emptied",
        )
        c = self.client()
        self.assertEqual(self.login(c, username="empty@example.com").status_code, 303)
        with self.app.state.database.new_session() as session:
            with immediate_begin(session):
                RolePermissionRepository(session).replace_for_role(seeded["role_id"], [])
        with self.assertLogs("restaurant.auth", level="WARNING") as logs:
            page = c.get("/admin/login")
        self.assertEqual(page.status_code, 403)
        output = "\n".join(logs.output)
        self.assertIn("login_blocked user='empty@example.com' reason=no_permissions stage=page", output)

    def test_login_throttle_engaged_log(self):
        c = self.client()
        with self.assertLogs("restaurant.auth", level="WARNING") as logs:
            for i in range(5):
                self.assertEqual(
                    self.login(c, username="admin", password=f"wrongpass{i}").status_code, 401
                )
        output = "\n".join(logs.output)
        self.assertIn("login_throttle_engaged user='admin'", output)
        self.assertIn(f"lock_seconds={self.app.state.login_throttle.lock_seconds}", output)

    def test_admin_path_resolved_log_has_source_without_path_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertLogs("restaurant.admin_path", level="INFO") as logs:
                app, _ = helpers.make_app(tmp)
            try:
                output = "\n".join(logs.output)
                self.assertIn("admin_path_resolved source=explicit", output)
                self.assertNotIn("/admin", output)
            finally:
                app.state.database.dispose()

    def test_admin_path_note_write_failure_is_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch(
                "app.backend.services.admin_path_policy.os.open",
                side_effect=OSError("readonly"),
            ):
                with self.assertLogs("restaurant.admin_path", level="WARNING") as logs:
                    app, _ = helpers.make_app(tmp)
            try:
                output = "\n".join(logs.output)
                self.assertIn("admin_path_note_write_failed", output)
                self.assertIn("readonly", output)
            finally:
                app.state.database.dispose()


if __name__ == "__main__":
    unittest.main()
