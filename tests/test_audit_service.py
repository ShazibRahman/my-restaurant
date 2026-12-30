import json
import tempfile
import time
import unittest
from pathlib import Path

from sqlalchemy import select

from app.backend.database import Database, immediate_begin
from app.backend.models import AdminUser, AuditLog, Role
from app.backend.repositories import (
    AdminUserRepository,
    AuditLogRepository,
    RolePermissionRepository,
    RoleRepository,
)
from app.backend.schemas import AdminUserOut
from app.backend.services.audit_service import AuditService


class RbacRepositoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "test.db")
        self.db.init_schema()
        self.session = self.db.new_session()

    def tearDown(self):
        self.session.close()
        self.db.dispose()
        self.tmp.cleanup()

    def test_role_and_permission_repositories(self):
        now = int(time.time())
        with immediate_begin(self.session):
            role = Role(name="manager", description="", created_at=now, updated_at=now)
            RoleRepository(self.session).add(role)
            RolePermissionRepository(self.session).replace_for_role(
                role.id, ["orders:view", "menu:view"]
            )
            user = AdminUser(
                name="Asha", username="asha@example.com", password_hash="hash",
                is_active=True, is_super_admin=False, role_id=role.id,
                password_initialized_at=now, created_at=now,
            )
            AdminUserRepository(self.session).add_user(user)
            self.session.flush()
            role_id, user_id = role.id, user.id

        with self.session.begin():
            roles = RoleRepository(self.session)
            found = roles.get_by_name("MANAGER")
            self.assertIsNotNone(found)
            self.assertEqual(found.id, role_id)
            self.assertEqual(
                set(RolePermissionRepository(self.session).list_for_role(role_id)),
                {"orders:view", "menu:view"},
            )
            self.assertEqual(
                RolePermissionRepository(self.session).permissions_for_user(user_id),
                frozenset({"orders:view", "menu:view"}),
            )
            self.assertEqual(
                AdminUserRepository(self.session).count_active_role_assignments(role_id), 1
            )

        with immediate_begin(self.session):
            RolePermissionRepository(self.session).replace_for_role(role_id, ["orders:view"])
        with self.session.begin():
            self.assertEqual(
                RolePermissionRepository(self.session).permissions_for_user(user_id),
                frozenset({"orders:view"}),
            )

    def test_admin_user_repository_super_and_staff_lists(self):
        now = int(time.time())
        with immediate_begin(self.session):
            repo = AdminUserRepository(self.session)
            super_user = AdminUser(
                name=None, username="owner@example.com", password_hash="hash",
                is_active=True, is_super_admin=True, password_initialized_at=now, created_at=now,
            )
            repo.add_user(super_user)
            staff = AdminUser(
                name="Asha", username="asha@example.com", password_hash="hash",
                is_active=True, is_super_admin=False, password_initialized_at=now, created_at=now,
            )
            repo.add_user(staff)
            deleted = AdminUser(
                name="Gone", username="gone@example.com", password_hash="hash",
                is_active=False, is_super_admin=False, deleted_at=now,
                password_initialized_at=now, created_at=now,
            )
            repo.add_user(deleted)
        with self.session.begin():
            repo = AdminUserRepository(self.session)
            self.assertEqual(repo.get_super_admin().username, "owner@example.com")
            staff_list = repo.list_staff()
            self.assertEqual([u.username for u in staff_list], ["owner@example.com", "asha@example.com"])

    def test_audit_record_strips_sensitive_keys_and_truncates_ua(self):
        now = int(time.time())
        with immediate_begin(self.session):
            owner = AdminUser(
                name=None, username="owner@example.com", password_hash="hash",
                is_active=True, is_super_admin=True, password_initialized_at=now, created_at=now,
            )
            AdminUserRepository(self.session).add_user(owner)
            owner_id = owner.id
        actor = AdminUserOut(
            id=owner_id, name=None, username="owner@example.com", is_super_admin=True,
            role_id=None, session_version=1, last_login_at=None,
        )
        with immediate_begin(self.session):
            AuditService(self.session).record(
                actor, "user_updated", "admin_user", 2,
                {"name": "Asha", "email": "a@example.com", "password_hash": "secret",
                 "nested": {"token": "raw", "safe": "ok", "api_secret": "x"}},
                client_ip="1.2.3.4", user_agent="x" * 300,
            )
        entry = self.session.scalars(select(AuditLog)).one()
        details = json.loads(entry.details)
        self.assertEqual(details, {"name": "Asha", "email": "a@example.com", "nested": {"safe": "ok"}})
        self.assertEqual(len(entry.user_agent), 200)
        self.assertEqual(entry.actor_user_id, actor.id)
        self.assertEqual(entry.client_ip, "1.2.3.4")


if __name__ == "__main__":
    unittest.main()
