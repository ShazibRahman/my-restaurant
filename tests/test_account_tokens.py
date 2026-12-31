import json
import os
import tempfile
import time
import unittest
from unittest import mock

from sqlalchemy import select

from app.backend.config.account_tokens import AccountTokenConfig
from app.backend.database import Database, immediate_begin
from app.backend.exceptions import DomainValidationError
from app.backend.models import AdminPasswordReset, AdminUser, AuditLog
from app.backend.repositories import AdminUserRepository
from app.backend.services import AccountTokenService, AdminAuthService
from app.backend.services.account_token_service import (
    PURPOSE_ACTIVATION,
    PURPOSE_RESET,
    purpose_for_password_state,
)


class AccountTokenConfigTests(unittest.TestCase):
    def test_env_defaults_validation_and_describe(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            config = AccountTokenConfig.from_env()
            self.assertEqual(config.setup_ttl_seconds, 86400)
            self.assertEqual(config.reset_ttl_seconds, 1800)
            self.assertEqual(config.email_cooldown_seconds, 900)
            self.assertEqual(config.describe("activation"), "24 hours")
            self.assertEqual(config.describe("reset"), "30 minutes")
        with mock.patch.dict(os.environ, {
            "ACCOUNT_SETUP_TTL_SECONDS": "3600", "ACCOUNT_RESET_TTL_SECONDS": "60",
            "ACCOUNT_EMAIL_COOLDOWN_SECONDS": "600",
        }, clear=True):
            config = AccountTokenConfig.from_env()
            self.assertEqual(config.email_cooldown_seconds, 600)
            self.assertEqual(config.describe("activation"), "1 hour")
            self.assertEqual(config.describe("reset"), "1 minute")
        for env in (
            {"ACCOUNT_SETUP_TTL_SECONDS": "0"},
            {"ACCOUNT_RESET_TTL_SECONDS": "-5"},
            {"ACCOUNT_SETUP_TTL_SECONDS": "bad"},
            {"ACCOUNT_SETUP_TTL_SECONDS": "0.5"},
            {"ACCOUNT_RESET_TTL_SECONDS": "1.5"},
            {"ACCOUNT_RESET_TTL_SECONDS": "inf"},
        ):
            with self.subTest(env=env), mock.patch.dict(os.environ, env, clear=True):
                with self.assertRaises(ValueError):
                    AccountTokenConfig.from_env()


class AccountTokenServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.tmp.name, "test.db"))
        self.db.init_schema()
        self.session = self.db.new_session()
        self.auth = AdminAuthService(self.session)
        self.super = self.auth.bootstrap_admin("owner@example.com", "oldpass123")
        self.now = [1000.0]
        self.config = AccountTokenConfig(86400, 1800)
        self.tokens = AccountTokenService(self.session, config=self.config, clock=lambda: self.now[0])

    def tearDown(self):
        self.session.close()
        self.db.dispose()
        self.tmp.cleanup()

    def _create_staff(self, email="staff@example.com"):
        now = int(time.time())
        with immediate_begin(self.session):
            user = AdminUser(
                name="Staff", username=email, password_hash=self.auth._hasher.hash("staffpass1"),
                is_active=True, is_super_admin=False,
                password_initialized_at=now, created_at=now,
            )
            AdminUserRepository(self.session).add_user(user)
            return user.id

    def test_create_super_admin_reset_only_matches_active_super_admin(self):
        self._create_staff()
        result = self.tokens.create_super_admin_reset("OWNER@example.com")
        self.assertIsNotNone(result)
        user, raw = result
        self.assertEqual(user.username, "owner@example.com")
        self.assertTrue(raw)
        self.assertIsNone(self.tokens.create_super_admin_reset("staff@example.com"))
        self.assertIsNone(self.tokens.create_super_admin_reset("nobody@example.com"))
        self.assertIsNone(self.tokens.create_super_admin_reset("not-an-email"))

    def test_token_is_hashed_expires_single_use_and_reissue_revokes_old(self):
        user, first = self.tokens.create_super_admin_reset("owner@example.com")
        self.assertTrue(self.tokens.validate_token(first))
        with self.db.new_session() as session:
            row = session.query(AdminPasswordReset).one()
            self.assertNotEqual(row.token_hash, first)
            self.assertEqual(row.purpose, "reset")
            self.assertEqual(row.expires_at, 1000 + 1800)
        _, second = self.tokens.create_super_admin_reset("owner@example.com")
        self.assertFalse(self.tokens.validate_token(first))
        self.assertTrue(self.tokens.validate_token(second))
        self.assertFalse(self.tokens.validate_token(second, allowed_purposes=("activation",)))
        self.now[0] = 2800.0
        self.assertFalse(self.tokens.validate_token(second))
        with self.assertRaises(DomainValidationError):
            self.tokens.set_password(second, "newpass123")
        self.now[0] = 1000.0
        updated = self.tokens.set_password(second, "newpass123", client_ip="1.2.3.4",
                                           user_agent="test-agent")
        self.assertEqual(updated.session_version, user.session_version + 1)
        self.assertFalse(self.tokens.validate_token(second))
        with self.db.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)
            audit = session.scalars(select(AuditLog).where(AuditLog.action == "password_set")).one()
            details = json.loads(audit.details)
            self.assertNotIn("newpass123", details)
            self.assertNotIn(second, json.dumps(details))
            self.assertEqual(audit.client_ip, "1.2.3.4")
        self.assertIsNone(self.auth.start_session("owner@example.com", "oldpass123"))
        self.assertIsNotNone(self.auth.start_session("owner@example.com", "newpass123"))

    def test_password_state_selects_account_email_purpose(self):
        self.assertEqual(purpose_for_password_state(None), PURPOSE_ACTIVATION)
        self.assertEqual(purpose_for_password_state(1000), PURPOSE_RESET)

    def test_issue_is_transaction_neutral_and_set_password_revalidates_state(self):
        staff_id = self._create_staff()
        with self.db.new_session() as session:
            with immediate_begin(session):
                user = AdminUserRepository(session).get_by_id(staff_id)
                service = AccountTokenService(session, config=self.config, clock=lambda: self.now[0])
                raw = service.issue(user, "activation")
        self.assertTrue(self.tokens.validate_token(raw))
        with immediate_begin(self.session):
            AdminUserRepository(self.session).get_by_id(staff_id).is_active = False
        with self.assertRaises(DomainValidationError):
            self.tokens.set_password(raw, "newpass123")

    def test_delete_token_removes_it(self):
        _, raw = self.tokens.create_super_admin_reset("owner@example.com")
        self.tokens.delete_token(raw)
        self.assertFalse(self.tokens.validate_token(raw))
        with self.db.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)


if __name__ == "__main__":
    unittest.main()
