import re
import tempfile
import unittest

from fastapi.testclient import TestClient

import tests.helpers as helpers
from app.backend.database import immediate_begin
from app.backend.exceptions import DomainValidationError, ForbiddenError
from app.backend.models import AdminUser
from app.backend.repositories import AdminUserRepository
from app.backend.schemas import AdminUserOut, ItemIn, RoleIn, StaffUserIn, TableIn
from app.backend.security import InMemoryResetCooldown
from app.backend.services import (
    AccountTokenService,
    MenuService,
    NotificationService,
    OrderService,
    RoleManagementService,
    TableService,
    UserManagementService,
)
from tests.fake_email_sender import FakeEmailSender


class UserManagementServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sender = FakeEmailSender()
        self.app, _ = helpers.make_app(
            self.tmp.name, admin_username="owner@example.com",
            email_sender=self.sender, public_base_url="http://testserver",
        )
        self.session = self.app.state.database.new_session()
        self.super = self._actor_from_repo(super_user=True)
        self.now = [1000.0]
        self.cooldown = InMemoryResetCooldown(ttl_seconds=900, clock=lambda: self.now[0])
        self.tokens = AccountTokenService(
            self.session, config=self.app.state.account_token_config,
            clock=lambda: self.now[0],
        )
        self.users = UserManagementService(self.session, self.tokens, self.cooldown)
        self.roles = RoleManagementService(self.session)

    def _actor_from_repo(self, *, email=None, super_user=False):
        with self.session.begin():
            repo = AdminUserRepository(self.session)
            row = repo.get_super_admin() if super_user else repo.get_by_username(email)
            return AdminUserOut(
                id=row.id, name=row.name, username=row.username,
                is_super_admin=row.is_super_admin, role_id=row.role_id,
                session_version=row.session_version, last_login_at=row.last_login_at,
            )

    def tearDown(self):
        self.session.close()
        self.app.state.database.dispose()
        self.tmp.cleanup()

    def _role(self, name, permissions):
        return self.roles.create_role(self.super, RoleIn(name=name, permissions=permissions))

    def test_account_email_cooldown_key_is_owned_by_user_management(self):
        self.assertEqual(UserManagementService.email_cooldown_key(42), "account-email:42")

    def test_create_enable_setup_login_disable_delete(self):
        role = self._role("Floor", ["orders:view"])
        created = self.users.create_user(
            self.super, StaffUserIn(name="Asha", username="asha@example.com", role_id=role.id),
        )
        self.assertEqual(created.status, "disabled")
        self.assertFalse(created.is_active)
        self.assertEqual(created.name, "Asha")
        from app.backend.services import AdminAuthService
        self.assertIsNone(AdminAuthService(self.session).start_session("asha@example.com", "s3cretpass"))
        with self.assertRaises(DomainValidationError):
            self.users.enable_user(self.super, created.id, email_ready=False)
        with self.session.begin():
            self.assertFalse(AdminUserRepository(self.session).get_by_id(created.id).is_active)

        enabled, raw = self.users.enable_user(self.super, created.id, email_ready=True)
        self.assertEqual(enabled.status, "setup_pending")
        self.assertTrue(raw)
        self.assertTrue(self.tokens.validate_token(raw))
        self.tokens.set_password(raw, "newpass123")
        self.assertFalse(self.tokens.validate_token(raw))
        self.assertIsNotNone(AdminAuthService(self.session).start_session("asha@example.com", "newpass123"))

        disabled = self.users.disable_user(self.super, created.id)
        self.assertEqual(disabled.status, "disabled")
        self.assertIsNone(AdminAuthService(self.session).start_session("asha@example.com", "newpass123"))
        deleted = self.users.delete_user(self.super, created.id)
        self.assertEqual(deleted.status, "deleted")
        self.assertIsNone(AdminAuthService(self.session).start_session("asha@example.com", "newpass123"))
        with self.assertRaises(DomainValidationError):
            self.users.create_user(
                self.super, StaffUserIn(name="Again", username="asha@example.com", role_id=role.id),
            )

    def test_new_staff_notification_baseline_starts_at_zero_unread(self):
        from app.backend.repositories import NotificationReadRepository, OrderRepository

        table_id = TableService(self.session).create_table(TableIn(name="T1"))
        category_id = MenuService(self.session).get_menu(include_hidden=True)[0].id
        item_id = MenuService(self.session).save_item(ItemIn(
            category_id=category_id, name="Coke", description="d",
            price="40.00", is_veg=True, is_available=True,
        ))
        orders = OrderService(self.session)
        orders.place_order(table_id, 1, "a" * 32, {item_id: 1})
        notifications = NotificationService(self.session)
        with self.session.begin():
            admin_id = AdminUserRepository(self.session).get_super_admin().id
        self.assertEqual(notifications.mark_all_read(admin_id), 1)
        role = self._role("Floor", ["orders:view"])
        created = self.users.create_user(
            self.super, StaffUserIn(
                name="Asha", username="asha@example.com", role_id=role.id,
            ),
        )
        with self.session.begin():
            self.assertEqual(
                NotificationReadRepository(self.session).get_read_through(created.id), 1,
            )
            self.assertEqual(
                OrderRepository(self.session).max_id(), 1,
            )
            self.assertEqual(notifications.feed(created.id).unread, 0)
        orders.place_order(table_id, 1, "a" * 32, {item_id: 1})
        with self.session.begin():
            self.assertEqual(notifications.feed(created.id).unread, 1)
            self.assertEqual(notifications.feed(admin_id).unread, 1)
            self.assertEqual(
                NotificationReadRepository(self.session).get_read_through(admin_id), 1,
            )

    def test_email_change_revokes_outstanding_tokens(self):
        role = self._role("Floor", ["orders:view"])
        created = self.users.create_user(
            self.super, StaffUserIn(name="Asha", username="asha@example.com", role_id=role.id),
        )
        _, raw = self.users.enable_user(self.super, created.id, email_ready=True)
        self.assertTrue(self.tokens.validate_token(raw))
        self.users.update_user(
            self.super, created.id,
            StaffUserIn(name="Asha", username="asha.new@example.com", role_id=role.id),
        )
        self.assertFalse(self.tokens.validate_token(raw))
        from app.backend.exceptions import DomainValidationError
        with self.assertRaises(DomainValidationError):
            self.tokens.set_password(raw, "newpass123")

    def test_account_email_cooldown_blocks_rapid_resend(self):
        role = self._role("Floor", ["orders:view"])
        created = self.users.create_user(
            self.super, StaffUserIn(name="Asha", username="asha@example.com", role_id=role.id),
        )
        _, first = self.users.enable_user(self.super, created.id, email_ready=True)
        self.users.disable_user(self.super, created.id)
        with self.assertRaises(DomainValidationError) as blocked:
            self.users.enable_user(self.super, created.id, email_ready=True)
        self.assertIn("15 minute", str(blocked.exception))
        with self.session.begin():
            self.assertFalse(AdminUserRepository(self.session).get_by_id(created.id).is_active)
        self.now[0] += 900
        _, second = self.users.enable_user(self.super, created.id, email_ready=True)
        self.assertTrue(second)
        self.assertFalse(self.tokens.validate_token(first))
        self.assertTrue(self.tokens.validate_token(second))
        with self.assertRaises(DomainValidationError):
            self.users.issue_reset(self.super, created.id, email_ready=True)
        self.now[0] += 900
        _, reset = self.users.issue_reset(self.super, created.id, email_ready=True)
        self.assertTrue(self.tokens.validate_token(reset))

    def test_enable_and_reset_clear_cooldown_when_audit_or_commit_fails(self):
        from unittest import mock

        from app.backend.services.audit_service import AuditService

        role = self._role("Floor", ["orders:view"])
        created = self.users.create_user(
            self.super, StaffUserIn(name="Asha", username="asha@example.com", role_id=role.id),
        )
        with mock.patch.object(AuditService, "record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self.users.enable_user(self.super, created.id, email_ready=True)
        self.assertEqual(self.cooldown.remaining(f"account-email:{created.id}"), 0)
        with self.session.begin():
            self.assertFalse(AdminUserRepository(self.session).get_by_id(created.id).is_active)
        _, raw = self.users.enable_user(self.super, created.id, email_ready=True)
        self.assertTrue(raw)
        self.tokens.set_password(raw, "newpass123")
        self.now[0] += 900
        with mock.patch.object(AuditService, "record", side_effect=RuntimeError("audit down")):
            with self.assertRaises(RuntimeError):
                self.users.issue_reset(self.super, created.id, email_ready=True)
        self.assertEqual(self.cooldown.remaining(f"account-email:{created.id}"), 0)
        _, reset = self.users.issue_reset(self.super, created.id, email_ready=True)
        self.assertTrue(self.tokens.validate_token(reset))

    def test_enable_existing_password_does_not_send_reset(self):
        role = self._role("Floor", ["orders:view"])
        created = self.users.create_user(
            self.super, StaffUserIn(name="Asha", username="asha@example.com", role_id=role.id),
        )
        _, raw = self.users.enable_user(self.super, created.id, email_ready=True)
        self.tokens.set_password(raw, "newpass123")
        self.users.disable_user(self.super, created.id)
        enabled, token = self.users.enable_user(self.super, created.id, email_ready=True)
        self.assertEqual(enabled.status, "active")
        self.assertIsNone(token)

    def test_list_users_exposes_self_and_manage_scope_flags(self):
        actor_perms = ["orders:view", "users:view", "users:edit"]
        helpers.seed_staff(self.app, "staff@example.com", actor_perms, role_name="Actor")
        low_ids = helpers.seed_staff(self.app, "low@example.com", ["orders:view"], role_name="Low")
        high_ids = helpers.seed_staff(
            self.app, "high@example.com", ["orders:view", "settings:edit"], role_name="High",
        )
        actor = self._actor_from_repo(email="staff@example.com")
        listed = {user.username: user for user in self.users.list_users(actor)}
        self.assertTrue(listed["staff@example.com"].is_self)
        self.assertFalse(listed["staff@example.com"].can_manage)
        self.assertTrue(listed["low@example.com"].can_manage)
        self.assertFalse(listed["high@example.com"].can_manage)
        self.assertFalse(listed["owner@example.com"].is_self)
        self.assertFalse(listed["owner@example.com"].can_manage)
        payload = StaffUserIn(name="Target", username="low@example.com", role_id=low_ids["role_id"])
        for blocked_id in (actor.id, high_ids["user_id"], self.super.id):
            with self.assertRaises(ForbiddenError):
                self.users.update_user(actor, blocked_id, payload)

    def test_delegation_blocks_escalation_self_and_super_admin(self):
        low_perms = ["orders:view", "users:view", "users:create", "users:edit",
                     "users:enable", "users:disable", "users:delete"]
        low_role = self._role("Delegated", low_perms)
        high_role = self._role("High", ["orders:view", "settings:edit"])
        low_ids = helpers.seed_staff(self.app, "staff@example.com", low_perms,
                                     role_name="Delegated")
        high_ids = helpers.seed_staff(self.app, "high@example.com", ["orders:view", "settings:edit"],
                                      role_name="High")
        low_actor = self._actor_from_repo(email="staff@example.com")
        high_target = self.users.create_user(
            self.super, StaffUserIn(name="High", username="high2@example.com", role_id=high_role.id),
        )
        # Super-created high target cannot be managed by lower actor.
        with self.assertRaises(ForbiddenError):
            self.users.update_user(
                low_actor, high_target.id,
                StaffUserIn(name="Hacked", username="hacked@example.com", role_id=high_role.id),
            )
        with self.assertRaises(ForbiddenError):
            self.users.disable_user(low_actor, high_target.id)
        with self.assertRaises(ForbiddenError):
            self.users.create_user(
                low_actor, StaffUserIn(name="Escalate", username="esc@example.com", role_id=high_role.id),
            )
        # Cannot manage self or Super Admin.
        with self.assertRaises(ForbiddenError):
            self.users.disable_user(low_actor, low_actor.id)
        with self.assertRaises(ForbiddenError):
            self.users.update_user(
                low_actor, self.super.id,
                StaffUserIn(name="Owner", username="owner@example.com", role_id=low_role.id),
            )
        # Can create and manage a lower/equal staff user.
        created = self.users.create_user(
            low_actor, StaffUserIn(name="Junior", username="junior@example.com", role_id=low_role.id),
        )
        self.assertEqual(created.status, "disabled")
        assignable = {role.id for role in self.users.assignable_roles(low_actor)}
        self.assertIn(low_role.id, assignable)
        self.assertNotIn(high_role.id, assignable)

    def test_reset_is_super_only_not_self_and_checks_email_before_mutation(self):
        role = self._role("Floor", ["orders:view"])
        created = self.users.create_user(
            self.super, StaffUserIn(name="Asha", username="asha@example.com", role_id=role.id),
        )
        self.users.enable_user(self.super, created.id, email_ready=True)
        with self.assertRaises(ForbiddenError):
            self.users.issue_reset(self.super, self.super.id, email_ready=True)
        low = helpers.seed_staff(self.app, "staff@example.com", ["orders:view", "users:view"],
                                 role_name="Floor2")
        low_actor = self._actor_from_repo(email="staff@example.com")
        with self.assertRaises(ForbiddenError):
            self.users.issue_reset(low_actor, created.id, email_ready=True)
        with self.assertRaises(DomainValidationError):
            self.users.issue_reset(self.super, created.id, email_ready=False)
        self.now[0] += 900
        _, raw = self.users.issue_reset(self.super, created.id, email_ready=True)
        self.assertTrue(self.tokens.validate_token(raw))
        with self.assertRaises(DomainValidationError):
            self.users.issue_reset(self.super, created.id, email_ready=False)


class UserRoutesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sender = FakeEmailSender()
        self.app, _ = helpers.make_app(
            self.tmp.name, admin_username="owner@example.com",
            email_sender=self.sender, public_base_url="http://testserver",
        )
        self.client = helpers.test_client(self.app)
        helpers.login_admin(self.client, username="owner@example.com")

    def tearDown(self):
        self.client.close()
        self.app.state.database.dispose()
        self.tmp.cleanup()

    def test_password_change_is_super_admin_only(self):
        self.assertIn("Account security", self.client.get("/admin/settings").text)
        helpers.seed_staff(self.app, "settings@example.com", ["settings:view"])
        staff = helpers.test_client(self.app)
        try:
            helpers.login_admin(staff, username="settings@example.com", password="s3cretpass")
            page = staff.get("/admin/settings")
            self.assertEqual(page.status_code, 200)
            self.assertNotIn("Account security", page.text)
            self.assertNotIn("/settings/password", page.text)
            blocked = staff.post("/admin/settings/password", data={
                "current_password": "s3cretpass",
                "new_password": "newpass123",
                "confirm_password": "newpass123",
            }, follow_redirects=False)
            self.assertEqual(blocked.status_code, 403)
        finally:
            staff.close()

    def test_second_account_login_blocked_in_same_browser(self):
        helpers.seed_staff(self.app, "second@example.com", ["orders:view"],
                           name="Second Staff")
        blocked = self.client.post("/admin/login", data={
            "username": "second@example.com", "password": "s3cretpass",
        }, follow_redirects=False)
        self.assertEqual(blocked.status_code, 403)
        self.assertIn("already signed in", blocked.text.lower())
        self.assertIn("Sign out of owner@example.com", blocked.text)
        self.assertEqual(self.client.get("/admin/users").status_code, 200)
        # The second account itself is not disabled; it can sign in on its own browser.
        other = helpers.test_client(self.app)
        try:
            login = other.post("/admin/login", data={
                "username": "second@example.com", "password": "s3cretpass",
            }, follow_redirects=False)
            self.assertEqual(login.status_code, 303)
        finally:
            other.close()
        self.assertEqual(self.client.post("/admin/logout", follow_redirects=False).status_code, 303)
        login = self.client.post("/admin/login", data={
            "username": "second@example.com", "password": "s3cretpass",
        }, follow_redirects=False)
        self.assertEqual(login.status_code, 303)

    def test_roleless_user_shows_no_role_not_super_admin(self):
        with self.app.state.database.new_session() as session:
            with immediate_begin(session):
                session.add(AdminUser(
                    name="No Role Staff", username="norole@example.com", password_hash="",
                    is_active=False, is_super_admin=False, role_id=None,
                    password_initialized_at=None, deleted_at=None,
                    session_version=1, created_at=1,
                ))
        page = self.client.get("/admin/users").text
        self.assertRegex(page, r"No Role Staff[\s\S]{0,400}No role")

    def test_email_disabled_shows_disabled_setup_enable_and_reset_controls(self):
        self.app.state.email_sender = None
        pending = helpers.seed_staff(
            self.app, "pending@example.com", ["orders:view"], is_active=False,
            password="", role_name="EmailGated",
        )
        initialized_disabled = helpers.seed_staff(
            self.app, "init-disabled@example.com", ["orders:view"], is_active=False,
            password="s3cretpass", role_name="EmailGated",
        )
        active = helpers.seed_staff(
            self.app, "active@example.com", ["orders:view"], password="s3cretpass",
            role_name="EmailGated",
        )
        page = self.client.get("/admin/users").text
        self.assertNotIn(f'/users/{pending["user_id"]}/enable', page)
        self.assertIn('title="Configure email to enable this user"', page)
        self.assertIn('aria-label="Cannot enable pending@example.com: configure email first"', page)
        self.assertIn("Configure email to enable", page)
        self.assertIn(f'/users/{initialized_disabled["user_id"]}/enable', page)
        self.assertNotIn(f'/users/{active["user_id"]}/reset-password', page)
        self.assertIn("Send password reset", page)
        self.assertIn(
            'title="Password reset email is unavailable — configure SMTP and PUBLIC_BASE_URL"',
            page,
        )

    def test_users_page_shows_self_out_of_scope_and_only_manageable_actions(self):
        manager_ids = helpers.seed_staff(
            self.app, "manager@example.com",
            ["orders:view", "users:view", "users:edit", "users:delete",
             "users:enable", "users:disable"],
            role_name="Manager",
        )
        low_ids = helpers.seed_staff(self.app, "low@example.com", ["orders:view"], role_name="Low")
        high_ids = helpers.seed_staff(
            self.app, "high@example.com", ["orders:view", "settings:edit"],
            role_name="High",
        )
        staff = helpers.test_client(self.app)
        try:
            self.assertEqual(staff.post("/admin/login", data={
                "username": "manager@example.com", "password": "s3cretpass",
            }, follow_redirects=False).status_code, 303)
            page = staff.get("/admin/users")
            self.assertEqual(page.status_code, 200)
            html = page.text
            self.assertIn("Your account", html)
            self.assertIn("Out of scope", html)
            self.assertIn("Protected", html)
            self.assertIn(f'action="/admin/users/{low_ids["user_id"]}/delete"', html)
            for hidden_id in (manager_ids["user_id"], high_ids["user_id"]):
                self.assertNotIn(f'action="/admin/users/{hidden_id}/delete"', html)
                self.assertNotIn(f'action="/admin/users/{hidden_id}/update"', html)
            self.assertNotIn('action="/admin/users/1/delete"', html)
        finally:
            staff.close()

    def test_http_enable_cooldown_blocks_second_email(self):
        self.client.post("/admin/roles", data={
            "name": "Floor", "description": "", "permissions": ["orders:view"],
        }, follow_redirects=False)
        with self.app.state.database.new_session() as session:
            with session.begin():
                from app.backend.repositories import RoleRepository
                role_id = RoleRepository(session).get_by_name("Floor").id
        self.client.post("/admin/users", data={
            "name": "Asha", "username": "asha@example.com", "role_id": str(role_id),
        }, follow_redirects=False)
        with self.app.state.database.new_session() as session:
            with session.begin():
                uid = AdminUserRepository(session).get_by_username("asha@example.com").id
        first = self.client.post(f"/admin/users/{uid}/enable", follow_redirects=False)
        self.assertEqual(first.status_code, 303)
        self.assertEqual(len(self.sender.sent), 1)
        self.client.post(f"/admin/users/{uid}/disable", follow_redirects=False)
        second = self.client.post(f"/admin/users/{uid}/enable", follow_redirects=False)
        self.assertEqual(second.status_code, 303)
        self.assertIn("err=", second.headers["location"])
        self.assertEqual(len(self.sender.sent), 1)

    def test_http_email_failure_clears_account_cooldown(self):
        self.client.post("/admin/roles", data={
            "name": "Retry Role", "description": "", "permissions": ["orders:view"],
        }, follow_redirects=False)
        with self.app.state.database.new_session() as session:
            with session.begin():
                from app.backend.repositories import RoleRepository
                role_id = RoleRepository(session).get_by_name("Retry Role").id
        self.client.post("/admin/users", data={
            "name": "Retry User", "username": "retry@example.com", "role_id": str(role_id),
        }, follow_redirects=False)
        with self.app.state.database.new_session() as session:
            with session.begin():
                uid = AdminUserRepository(session).get_by_username("retry@example.com").id
        self.sender.fail = RuntimeError("smtp down")
        self.client.post(f"/admin/users/{uid}/enable", follow_redirects=False)
        with self.app.state.database.new_session() as session:
            with session.begin():
                user = AdminUserRepository(session).get_by_username("retry@example.com")
                self.assertFalse(user.is_active)
                self.assertIsNone(user.password_initialized_at)
        self.sender.fail = None
        retry = self.client.post(f"/admin/users/{uid}/enable", follow_redirects=False)
        self.assertEqual(retry.status_code, 303)
        self.assertNotIn("err=", retry.headers["location"])
        self.assertEqual(len(self.sender.sent), 1)

    def test_http_create_enable_email_setup_login_and_protected_super(self):
        self.client.post("/admin/roles", data={
            "name": "Floor", "description": "", "permissions": ["orders:view"],
        }, follow_redirects=False)
        with self.app.state.database.new_session() as session:
            with session.begin():
                from app.backend.repositories import RoleRepository
                role_id = RoleRepository(session).get_by_name("Floor").id
        created = self.client.post("/admin/users", data={
            "name": "Asha", "username": "asha@example.com", "role_id": str(role_id),
        }, follow_redirects=False)
        self.assertEqual(created.status_code, 303)
        self.assertIn("User+created", created.headers["location"])
        self.assertIn("Asha", self.client.get("/admin/users").text)

        with self.app.state.database.new_session() as session:
            with session.begin():
                uid = AdminUserRepository(session).get_by_username("asha@example.com").id

        enabled = self.client.post(f"/admin/users/{uid}/enable", follow_redirects=False)
        self.assertEqual(enabled.status_code, 303)
        self.assertEqual(len(self.sender.sent), 1)
        match = re.search(r"/reset-password\?token=([A-Za-z0-9_-]+)", self.sender.sent[-1]["text"])
        self.assertIsNotNone(match)
        token = match.group(1)

        anon = helpers.test_client(self.app)
        try:
            self.assertEqual(anon.post("/admin/reset-password", data={
                "token": token, "new_password": "newpass123", "confirm_password": "newpass123",
            }, follow_redirects=False).status_code, 303)
            self.assertEqual(anon.post("/admin/login", data={
                "username": "asha@example.com", "password": "newpass123",
            }, follow_redirects=False).status_code, 303)
        finally:
            anon.close()

        # Super Admin protection: forged reset id fails with 403.
        self.assertEqual(self.client.post("/admin/users/1/reset-password",
                                          follow_redirects=False).status_code, 403)

        staff = helpers.test_client(self.app)
        try:
            helpers.login_admin(staff, username="asha@example.com", password="newpass123")
            self.assertEqual(staff.get("/admin/roles", follow_redirects=False).status_code, 403)
            self.assertEqual(staff.get("/admin/users", follow_redirects=False).status_code, 403)
            orders = staff.get("/admin/orders")
            self.assertEqual(orders.status_code, 200)
            self.assertNotIn("Mark served", orders.text)
            self.assertNotIn("/admin/users", orders.text)
        finally:
            staff.close()

    def test_user_create_logs_subject_context(self):
        self.client.post("/admin/roles", data={
            "name": "Floor", "description": "", "permissions": ["orders:view"],
        }, follow_redirects=False)
        with self.app.state.database.new_session() as session:
            with session.begin():
                from app.backend.repositories import RoleRepository
                role_id = RoleRepository(session).get_by_name("Floor").id
        with self.assertLogs("restaurant.users", level="INFO") as logs:
            created = self.client.post("/admin/users", data={
                "name": "New Staff", "username": "newstaff@example.com",
                "role_id": str(role_id),
            }, follow_redirects=False)
        self.assertEqual(created.status_code, 303)
        output = "\n".join(logs.output)
        self.assertIn("user_created", output)
        self.assertIn("method=POST path='<admin>/users'", output)
        self.assertIn("user_id=", output)
        self.assertIn("username='newstaff@example.com'", output)
        self.assertIn(f"role_id={role_id}", output)


if __name__ == "__main__":
    unittest.main()
