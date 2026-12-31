import tempfile
import time
import unittest
from pathlib import Path

from app.backend.database import Database, immediate_begin
from app.backend.models import AdminUser
from app.backend.repositories import AdminUserRepository, NotificationReadRepository


class NotificationReadRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "repo.db")
        self.db.init_schema()
        self.session = self.db.new_session()

    def tearDown(self):
        self.session.close()
        self.db.dispose()
        self.tmp.cleanup()

    def _add_admin(self, username):
        now = int(time.time())
        user = AdminUser(
            username=username, password_hash="x", is_active=True,
            created_at=now, session_version=1,
        )
        with immediate_begin(self.session):
            AdminUserRepository(self.session).add_user(user)
        return user

    def test_set_read_through_upserts_and_seed_missing_preserves_existing(self):
        repo = NotificationReadRepository(self.session)
        first = self._add_admin("first@example.com")
        second = self._add_admin("second@example.com")
        with self.session.begin():
            self.assertIsNone(repo.get_read_through(first.id))
            self.assertIsNone(repo.get_read_through(second.id))

        with immediate_begin(self.session):
            self.assertEqual(repo.set_read_through(first.id, 7), 7)
        with self.session.begin():
            self.assertEqual(repo.get_read_through(first.id), 7)
        with immediate_begin(self.session):
            self.assertEqual(repo.set_read_through(first.id, 9), 9)
        with self.session.begin():
            self.assertEqual(repo.get_read_through(first.id), 9)

        with immediate_begin(self.session):
            self.assertEqual(repo.seed_missing(5), 1)
        with self.session.begin():
            self.assertEqual(repo.get_read_through(first.id), 9)
            self.assertEqual(repo.get_read_through(second.id), 5)

        with immediate_begin(self.session):
            self.assertEqual(repo.seed_missing(99), 0)
        with self.session.begin():
            self.assertEqual(repo.get_read_through(first.id), 9)
            self.assertEqual(repo.get_read_through(second.id), 5)


if __name__ == "__main__":
    unittest.main()
