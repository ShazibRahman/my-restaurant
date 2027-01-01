import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import tests.helpers as helpers
from app.backend.models import AdminPasswordReset, AdminUser
from app.backend.security import InMemoryResetCooldown
from tests.fake_email_sender import FakeEmailSender


class PasswordResetAppTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sender = FakeEmailSender()
        self.app, _ = helpers.make_app(
            self.tmp.name,
            admin_username="owner@example.com",
            email_sender=self.sender,
            public_base_url="http://testserver",
        )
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

    def login(self, client, username="owner@example.com", password="s3cretpass"):
        return client.post("/admin/login", data={"username": username, "password": password},
                           follow_redirects=False)

    def request_token(self, client, email="owner@example.com"):
        response = client.post("/admin/forgot-password", data={"email": email}, follow_redirects=False)
        self.assertEqual(response.status_code, 200)
        self.assertIn("If that email is registered", response.text)
        self.assertGreaterEqual(len(self.sender.sent), 1)
        match = re.search(r"/admin/reset-password\?token=([A-Za-z0-9_-]+)", self.sender.sent[-1]["text"])
        self.assertIsNotNone(match)
        return match.group(1)

    def test_forgot_and_reset_flow_with_email_enabled(self):
        old_session = self.client()
        self.assertEqual(self.login(old_session).status_code, 303)
        self.assertEqual(old_session.get("/admin/orders").status_code, 200)

        anon = self.client()
        login_page = anon.get("/admin/login").text
        self.assertIn("Forgot password?", login_page)
        self.assertIn('href="/admin/forgot-password"', login_page)
        forgot_page = anon.get("/admin/forgot-password")
        self.assertEqual(forgot_page.status_code, 200)
        self.assertIn('id="forgot-form"', forgot_page.text)
        self.assertIn('id="forgot-submit"', forgot_page.text)
        self.assertIn('/static/forgot.js', forgot_page.text)
        forgot_js = (Path(__file__).resolve().parent.parent / "app/web/static/forgot.js").read_text()
        self.assertIn("Sending…", forgot_js)
        self.assertIn('addEventListener("submit"', forgot_js)
        self.assertIn("submitting", forgot_js)

        unknown = anon.post("/admin/forgot-password", data={"email": "nobody@example.com"},
                            follow_redirects=False)
        self.assertEqual(unknown.status_code, 200)
        self.assertIn("If that email is registered", unknown.text)
        self.assertEqual(self.sender.sent, [])

        token = self.request_token(anon)
        self.assertEqual(self.sender.sent[0]["to"], "owner@example.com")
        self.assertIn("30 minutes", self.sender.sent[0]["text"])
        self.assertIn("Reset your admin password", self.sender.sent[0]["html"])
        self.assertIn("token=", self.sender.sent[0]["html"])
        self.assertIn("cid:brand-logo", self.sender.sent[0]["html"])
        self.assertEqual(len(self.sender.sent[0]["inline_images"]), 1)
        self.assertEqual(self.sender.sent[0]["inline_images"][0].content_id, "brand-logo")
        reset_response = anon.post("/admin/forgot-password", data={"email": "owner@example.com"},
                                   follow_redirects=False)
        self.assertEqual(reset_response.status_code, 200)
        self.assertIn("forgot-cooldown", reset_response.text)
        self.assertIn("/static/forgot.js", reset_response.text)
        with self.app.state.database.new_session() as session:
            row = session.query(AdminPasswordReset).one()
            self.assertNotEqual(row.token_hash, token)
            self.assertEqual(row.expires_at - row.created_at, 1800)

        page = anon.get(f"/admin/reset-password?token={token}")
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page.headers.get("cache-control"), "no-store")
        self.assertIn(f'value="{token}"', page.text)

        # Invalid password does not consume the token.
        bad = anon.post("/admin/reset-password", data={
            "token": token, "new_password": "newpass123", "confirm_password": "different123",
        }, follow_redirects=False)
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(anon.get(f"/admin/reset-password?token={token}").status_code, 200)
        with self.app.state.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 1)

        ok = anon.post("/admin/reset-password", data={
            "token": token, "new_password": "newpass123", "confirm_password": "newpass123",
        }, follow_redirects=False)
        self.assertEqual(ok.status_code, 303)
        self.assertEqual(ok.headers["location"], "/admin/login?ok=Password+reset.+Sign+in+with+your+new+password.")
        self.assertEqual(old_session.get("/admin/orders", follow_redirects=False).status_code, 303)
        self.assertEqual(self.login(anon, password="s3cretpass").status_code, 401)
        self.assertEqual(self.login(anon, password="newpass123").status_code, 303)
        with self.app.state.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)

        reused = anon.get(f"/admin/reset-password?token={token}")
        self.assertEqual(reused.status_code, 400)
        self.assertEqual(reused.headers.get("cache-control"), "no-store")
        self.assertIn("invalid or has expired", reused.text)

    def test_invalid_email_and_rate_limit(self):
        client = self.client()
        bad = client.post("/admin/forgot-password", data={"email": "not-an-email"},
                          follow_redirects=False)
        self.assertEqual(bad.status_code, 303)
        self.assertIn("err=", bad.headers["location"])
        self.assertEqual(self.sender.sent, [])
        for _ in range(5):
            response = client.post("/admin/forgot-password", data={"email": "nobody@example.com"},
                                   follow_redirects=False)
            self.assertEqual(response.status_code, 200)
        limited = client.post("/admin/forgot-password", data={"email": "nobody@example.com"},
                              follow_redirects=False)
        self.assertEqual(limited.status_code, 429)
        self.assertIn("retry-after", {k.lower() for k in limited.headers})

    def test_reset_rejections_keep_log_events_and_render_statuses(self):
        client = self.client()
        with self.assertLogs("restaurant.auth", level="INFO") as logs:
            bad_email = client.post("/admin/forgot-password", data={"email": "not-an-email"},
                                    follow_redirects=False)
            bad_token = client.post("/admin/reset-password", data={
                "token": "bad-token", "new_password": "newpass123",
                "confirm_password": "newpass123",
            }, follow_redirects=False)
        self.assertEqual(bad_email.status_code, 303)
        self.assertEqual(bad_token.status_code, 400)
        output = "\n".join(logs.output)
        self.assertIn("password_reset_rejected", output)
        self.assertIn("password_reset_failed", output)

    def test_send_failure_deletes_created_token_and_stays_generic(self):
        client = self.client()
        self.sender.fail = RuntimeError("smtp down")
        response = client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                               follow_redirects=False)
        self.assertEqual(response.status_code, 200)
        self.assertIn("If that email is registered", response.text)
        self.assertEqual(self.sender.sent, [])
        with self.app.state.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)

        self.sender.fail = None
        token = self.request_token(client)
        self.assertTrue(token)

    def test_background_send_failure_deletes_only_new_token_and_clears_cooldown(self):
        client = self.client()
        old_token = self.request_token(client)
        self.app.state.reset_cooldown = InMemoryResetCooldown(ttl_seconds=120)
        self.sender.fail = RuntimeError("smtp down")
        response = client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                               follow_redirects=False)
        self.assertEqual(response.status_code, 200)
        self.assertIn("If that email is registered", response.text)
        self.assertEqual(len(self.sender.sent), 1)
        with self.app.state.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)
        self.assertEqual(
            self.app.state.reset_cooldown.remaining("testclient|owner@example.com"), 0
        )
        self.assertEqual(client.get(f"/admin/reset-password?token={old_token}").status_code, 400)

    def test_forgot_password_skip_logs_no_active_super_admin(self):
        helpers.seed_staff(self.app, "staff@example.com", ["orders:view"])
        client = self.client()
        with self.assertLogs("restaurant.auth", level="INFO") as logs:
            for email in ("nobody@example.com", "staff@example.com"):
                response = client.post("/admin/forgot-password", data={"email": email},
                                       follow_redirects=False)
                self.assertEqual(response.status_code, 200)
                self.assertIn("If that email is registered", response.text)
        self.assertEqual(self.sender.sent, [])
        output = "\n".join(logs.output)
        for email in ("nobody@example.com", "staff@example.com"):
            self.assertIn(
                "password_reset_skipped reason=no_active_super_admin "
                f"email={email!r} scope=super_admin",
                output,
            )
        self.assertNotIn("password_reset_email_queued", output)
        with self.app.state.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)

    def test_forgot_password_exception_clears_cooldown_but_none_keeps_it(self):
        from unittest import mock
        from app.backend.services import AccountTokenService

        client = self.client()
        with mock.patch.object(AccountTokenService, "create_super_admin_reset", side_effect=RuntimeError("db down")):
            with self.assertLogs("restaurant.auth", level="ERROR") as logs:
                with self.assertRaises(RuntimeError):
                    client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                                follow_redirects=False)
        output = "\n".join(logs.output)
        self.assertIn("password_reset_failed stage=create_token email='owner@example.com'", output)
        self.assertIn("RuntimeError: db down", output)
        self.assertEqual(self.app.state.reset_cooldown.remaining("testclient|owner@example.com"), 0)

        with mock.patch.object(AccountTokenService, "create_super_admin_reset", return_value=None):
            response = client.post("/admin/forgot-password", data={"email": "nobody@example.com"},
                                   follow_redirects=False)
        self.assertEqual(response.status_code, 200)
        self.assertGreater(
            self.app.state.reset_cooldown.remaining("testclient|nobody@example.com"), 0
        )

    def test_password_reset_flow_logs_events_without_token(self):
        client = self.client()
        with self.assertLogs("restaurant.auth", level="INFO") as logs:
            token = self.request_token(client)
            client.get(f"/admin/reset-password?token={token}")
            client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                        follow_redirects=False)
            ok = client.post("/admin/reset-password", data={
                "token": token, "new_password": "newpass123", "confirm_password": "newpass123",
            }, follow_redirects=False)
        self.assertEqual(ok.status_code, 303)
        output = "\n".join(logs.output)
        for event in (
            "password_reset_requested", "password_reset_email_queued",
            "password_reset_email_sent", "password_reset_cooldown_active",
            "password_reset_succeeded",
        ):
            self.assertIn(event, output)
        self.assertNotIn(token, output)

    def test_password_change_logs_events_without_passwords(self):
        client = self.client()
        self.assertEqual(self.login(client).status_code, 303)
        with self.assertLogs("restaurant.auth", level="INFO") as logs:
            bad = client.post("/admin/settings/password", data={
                "current_password": "wrongpass123",
                "new_password": "newpass123",
                "confirm_password": "newpass123",
            }, follow_redirects=False)
            ok = client.post("/admin/settings/password", data={
                "current_password": "s3cretpass",
                "new_password": "newpass123",
                "confirm_password": "newpass123",
            }, follow_redirects=False)
        self.assertEqual(bad.status_code, 303)
        self.assertEqual(ok.status_code, 303)
        output = "\n".join(logs.output)
        self.assertIn("password_change_failed", output)
        self.assertIn("password_changed", output)
        self.assertNotIn("s3cretpass", output)
        self.assertNotIn("newpass123", output)

    def test_payload_construction_failure_cleans_token_and_cooldown(self):
        client = self.client()
        original = self.app.state.templates.env.get_template

        def failing_get_template(name, *args, **kwargs):
            if name == "email/password_reset.html":
                raise RuntimeError("template broken")
            return original(name, *args, **kwargs)

        with mock.patch.object(self.app.state.templates.env, "get_template", side_effect=failing_get_template):
            response = client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                                   follow_redirects=False)
        self.assertEqual(response.status_code, 200)
        self.assertIn("If that email is registered", response.text)
        self.assertEqual(self.sender.sent, [])
        with self.app.state.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)
        self.assertEqual(self.app.state.reset_cooldown.remaining("testclient|owner@example.com"), 0)
        self.assertIsNotNone(self.request_token(client))

    def test_email_delivery_failure_logs_context_without_token(self):
        client = self.client()
        self.sender.fail = RuntimeError("smtp down")
        with self.assertLogs("restaurant.auth", level="ERROR") as logs:
            response = client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                                   follow_redirects=False)
        self.assertEqual(response.status_code, 200)
        output = "\n".join(logs.output)
        self.assertIn("password_reset_email_failed", output)
        self.assertIn("to='owner@example.com'", output)
        self.assertIn("purpose=reset", output)
        self.assertIn("stage=send", output)
        self.assertIn("error_type=RuntimeError", output)
        self.assertIn("detail='smtp down'", output)
        self.assertNotIn("token=", output)

    def test_email_delivery_prepare_failure_logs_stage_and_cleans_token(self):
        client = self.client()

        def failing_describe(purpose):
            raise RuntimeError("config missing")

        with mock.patch.object(self.app.state.account_token_config, "describe", side_effect=failing_describe):
            with self.assertLogs("restaurant.auth", level="ERROR") as logs:
                response = client.post("/admin/forgot-password",
                                       data={"email": "owner@example.com"},
                                       follow_redirects=False)
        self.assertEqual(response.status_code, 200)
        output = "\n".join(logs.output)
        self.assertIn("password_reset_email_failed", output)
        self.assertIn("purpose=reset", output)
        self.assertIn("stage=prepare", output)
        self.assertIn("error_type=RuntimeError", output)
        self.assertIn("detail='config missing'", output)
        self.assertEqual(
            self.app.state.reset_cooldown.remaining("testclient|owner@example.com"), 0
        )
        self.assertIsNotNone(self.request_token(client))

    def test_email_token_cleanup_failure_is_logged_and_cooldown_cleared(self):
        from app.backend.services import AccountTokenService

        client = self.client()
        self.sender.fail = RuntimeError("smtp down")
        with mock.patch.object(
            AccountTokenService, "delete_token", side_effect=RuntimeError("db locked"),
        ):
            with self.assertLogs("restaurant.auth", level="ERROR") as logs:
                response = client.post("/admin/forgot-password",
                                       data={"email": "owner@example.com"},
                                       follow_redirects=False)
        self.assertEqual(response.status_code, 200)
        output = "\n".join(logs.output)
        self.assertIn("password_reset_cleanup_failed", output)
        self.assertIn("to='owner@example.com'", output)
        self.assertIn("purpose=reset", output)
        self.assertIn("stage=cleanup", output)
        self.assertIn("error_type=RuntimeError", output)
        self.assertIn("detail='db locked'", output)
        self.assertEqual(
            self.app.state.reset_cooldown.remaining("testclient|owner@example.com"), 0
        )

    def test_token_page_rate_limits_log_stage_view_and_submit(self):
        client = self.client()
        for _ in range(30):
            self.assertEqual(client.get("/admin/reset-password?token=x").status_code, 400)
        with self.assertLogs("restaurant.auth", level="WARNING") as logs:
            view = client.get("/admin/reset-password?token=x")
        self.assertEqual(view.status_code, 429)
        self.assertIn("password_reset_rate_limited stage=view", "\n".join(logs.output))

        for _ in range(5):
            response = client.post("/admin/reset-password", data={
                "token": "x", "new_password": "newpass123", "confirm_password": "newpass123",
            }, follow_redirects=False)
            self.assertEqual(response.status_code, 400)
        with self.assertLogs("restaurant.auth", level="WARNING") as logs:
            submit = client.post("/admin/reset-password", data={
                "token": "x", "new_password": "newpass123", "confirm_password": "newpass123",
            }, follow_redirects=False)
        self.assertEqual(submit.status_code, 429)
        self.assertIn("password_reset_rate_limited stage=submit", "\n".join(logs.output))

    def test_forgot_cooldown_countdown_and_token_kept(self):
        now = [1000.0]
        self.app.state.reset_cooldown = InMemoryResetCooldown(ttl_seconds=120, clock=lambda: now[0])
        client = self.client()
        first = client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                            follow_redirects=False)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(self.sender.sent), 1)
        self.assertIn('id="forgot-cooldown"', first.text)
        self.assertIn('aria-hidden="true"', first.text)
        self.assertIn('id="forgot-cooldown-live" role="status"', first.text)
        self.assertNotIn('id="forgot-cooldown" data-seconds="120" role="status"', first.text)
        self.assertIn('data-seconds="120"', first.text)
        self.assertIn('id="forgot-submit" type="submit" disabled', first.text)

        second = client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                             follow_redirects=False)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(len(self.sender.sent), 1)
        self.assertIn('data-seconds="120"', second.text)
        with self.app.state.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 1)

        now[0] = 1060.0
        third = client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                            follow_redirects=False)
        self.assertEqual(third.status_code, 200)
        self.assertEqual(len(self.sender.sent), 1)
        self.assertIn('data-seconds="60"', third.text)
        self.assertIn("in 1:00", third.text)

        now[0] = 1121.0
        fourth = client.post("/admin/forgot-password", data={"email": "owner@example.com"},
                             follow_redirects=False)
        self.assertEqual(fourth.status_code, 200)
        self.assertEqual(len(self.sender.sent), 2)
        with self.app.state.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 1)

    def test_tampered_and_expired_tokens_rejected(self):
        client = self.client()
        token = self.request_token(client)
        self.assertEqual(client.get(f"/admin/reset-password?token=x{token}").status_code, 400)
        with self.app.state.database.new_session() as session:
            row = session.query(AdminPasswordReset).one()
            row.expires_at = 0
            session.commit()
        self.assertEqual(client.get(f"/admin/reset-password?token={token}").status_code, 400)
        response = client.post("/admin/reset-password", data={
            "token": token, "new_password": "newpass123", "confirm_password": "newpass123",
        }, follow_redirects=False)
        self.assertEqual(response.status_code, 400)
        self.assertIn("invalid or has expired", response.text)

    def test_email_disabled_hides_link_and_returns_404(self):
        with tempfile.TemporaryDirectory() as other:
            app, _ = helpers.make_app(other, admin_username="owner@example.com")
            client = helpers.test_client(app)
            try:
                login_page = client.get("/admin/login").text
                self.assertNotIn("Forgot password?", login_page)
                self.assertNotIn("/admin/forgot-password", login_page)
                self.assertEqual(client.get("/admin/forgot-password").status_code, 404)
                self.assertEqual(client.post("/admin/forgot-password", data={"email": "owner@example.com"}).status_code, 404)
                self.assertEqual(client.get("/admin/reset-password?token=x").status_code, 400)
                self.assertEqual(client.post("/admin/reset-password", data={
                    "token": "x", "new_password": "newpass123", "confirm_password": "newpass123",
                }).status_code, 400)
                with app.state.database.new_session() as session:
                    self.assertEqual(session.query(AdminPasswordReset).count(), 0)
            finally:
                client.close()
                app.state.database.dispose()

    def test_enabled_requires_valid_public_base_url(self):
        for invalid in (
            "localhost:8765", "http://bad url", "http://[bad", "http://example.com/?x=1",
            "http://example.com/#x", 'http://example.com"bad', "http://example.com/<bad",
            "http://example.com/'bad", "http://user:pass@example.com", "http://example.com:99999",
        ):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as other:
                sender = FakeEmailSender()
                app, _ = helpers.make_app(
                    other,
                    admin_username="owner@example.com",
                    email_sender=sender,
                    public_base_url=invalid,
                )
                try:
                    self.assertIsNone(app.state.email_sender)
                    client = helpers.test_client(app)
                    try:
                        self.assertNotIn("Forgot password?", client.get("/admin/login").text)
                        self.assertEqual(client.get("/admin/forgot-password").status_code, 404)
                    finally:
                        client.close()
                finally:
                    app.state.database.dispose()

    def test_none_reset_cooldown_uses_default_in_memory(self):
        with tempfile.TemporaryDirectory() as other:
            app, _ = helpers.make_app(
                other, admin_username="owner@example.com", reset_cooldown=None,
                email_sender=FakeEmailSender(),
            )
            try:
                self.assertIsInstance(app.state.reset_cooldown, InMemoryResetCooldown)
            finally:
                app.state.database.dispose()

    def test_existing_legacy_admin_is_renamed_to_email_on_startup(self):
        with tempfile.TemporaryDirectory() as other:
            app1, _ = helpers.make_app(other, admin_username="owner")
            app1.state.database.dispose()
            app2, _ = helpers.make_app(other, admin_username="owner@example.com")
            client = helpers.test_client(app2)
            try:
                with app2.state.database.new_session() as session:
                    user = session.query(AdminUser).one()
                    self.assertEqual(user.username, "owner@example.com")
                self.assertEqual(self.login(client, username="owner", password="s3cretpass").status_code, 401)
                self.assertEqual(self.login(client, username="owner@example.com", password="s3cretpass").status_code, 303)
            finally:
                client.close()
                app2.state.database.dispose()
