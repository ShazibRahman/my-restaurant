import unittest

from app.backend.exceptions import DomainValidationError
from app.backend.models import AdminPasswordReset
from app.backend.services import AdminAuthService, PasswordResetService


class PasswordResetServiceTests(unittest.TestCase):
    def setUp(self):
        import os
        import tempfile
        from app.backend.database import Database

        self.tmp = tempfile.TemporaryDirectory()
        self.database = Database(os.path.join(self.tmp.name, "test.db"))
        self.database.init_schema()
        self.session = self.database.new_session()
        self.auth = AdminAuthService(self.session)
        self.auth.bootstrap_admin("owner@example.com", "oldpass123")
        self.now = [1000.0]
        self.resets = PasswordResetService(self.session, clock=lambda: self.now[0])

    def tearDown(self):
        self.session.close()
        self.database.dispose()
        self.tmp.cleanup()

    def test_create_unknown_or_invalid_email_returns_none(self):
        self.assertIsNone(self.resets.create_reset("nobody@example.com"))
        self.assertIsNone(self.resets.create_reset("not-an-email"))
        self.assertIsNone(self.resets.create_reset(""))

    def test_token_is_hashed_expires_and_new_request_keeps_old_token(self):
        user, token = self.resets.create_reset("Owner@Example.com")
        self.assertEqual(user.username, "owner@example.com")
        self.assertEqual(user.session_version, 1)
        self.assertTrue(self.resets.validate_token(token))
        with self.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).one().admin_user_id, user.id)
            from app.backend.models import AdminUser
            self.assertEqual(session.query(AdminUser).one().session_version, 1)
        with self.database.new_session() as session:
            rows = session.query(AdminPasswordReset).all()
            self.assertEqual(len(rows), 1)
            self.assertNotEqual(rows[0].token_hash, token)
            self.assertEqual(rows[0].expires_at, 1000 + 1800)
        self.assertTrue(self.resets.validate_token(token))
        _, second = self.resets.create_reset("owner@example.com")
        self.assertTrue(self.resets.validate_token(token))
        self.assertTrue(self.resets.validate_token(second))
        with self.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 2)
        self.now[0] = 2800.0
        self.assertFalse(self.resets.validate_token(token))
        self.assertFalse(self.resets.validate_token(second))
        with self.assertRaises(DomainValidationError):
            self.resets.reset_password(second, "newpass123")
        self.now[0] = 1000.0

    def test_successful_reset_revokes_all_old_tokens(self):
        _, first = self.resets.create_reset("owner@example.com")
        _, second = self.resets.create_reset("owner@example.com")
        self.assertTrue(self.resets.validate_token(first))
        self.assertTrue(self.resets.validate_token(second))
        self.resets.reset_password(second, "newpass123")
        self.assertFalse(self.resets.validate_token(first))
        self.assertFalse(self.resets.validate_token(second))
        with self.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)

    def test_reset_is_single_use_bumps_session_version_and_clears_tokens(self):
        _, token = self.resets.create_reset("owner@example.com")
        with self.assertRaises(DomainValidationError):
            self.resets.reset_password(token, "short")
        self.assertTrue(self.resets.validate_token(token))
        from unittest import mock
        original_hash = self.resets._hasher.hash
        transaction_states = []
        def hashing(pw):
            transaction_states.append(self.session.in_transaction())
            return original_hash(pw)
        with mock.patch.object(self.resets._hasher, "hash", side_effect=hashing):
            updated = self.resets.reset_password(token, "newpass123")
        self.assertEqual(transaction_states, [False])
        self.assertEqual(updated.session_version, 2)
        with self.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)
        self.assertFalse(self.resets.validate_token(token))
        self.assertIsNone(self.auth.start_session("owner@example.com", "oldpass123"))
        self.assertIsNotNone(self.auth.start_session("owner@example.com", "newpass123"))
        with self.assertRaises(DomainValidationError):
            self.resets.reset_password(token, "another123")

    def test_password_change_and_env_reset_clear_pending_tokens(self):
        user, token = self.resets.create_reset("owner@example.com")
        self.assertTrue(self.resets.validate_token(token))
        self.auth.change_password(user.id, "oldpass123", "changed123")
        self.assertFalse(self.resets.validate_token(token))
        _, token2 = self.resets.create_reset("owner@example.com")
        self.auth.bootstrap_admin("owner@example.com", "breached456", reset=True)
        self.assertFalse(self.resets.validate_token(token2))

    def test_delete_reset_removes_token(self):
        _, token = self.resets.create_reset("owner@example.com")
        self.resets.delete_reset(token)
        self.assertFalse(self.resets.validate_token(token))
        with self.database.new_session() as session:
            self.assertEqual(session.query(AdminPasswordReset).count(), 0)
