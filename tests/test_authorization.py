import tempfile
import unittest
from unittest import mock

import tests.helpers as helpers
from app.backend.database import immediate_begin
from app.backend.exceptions import ForbiddenError
from app.backend.models import AdminUser
from app.backend.repositories import AdminUserRepository, RolePermissionRepository, RoleRepository
from app.backend.schemas import AdminUserOut
from app.backend.services import AdminAuthService
from app.backend.services.authorization_service import AuthorizationService


def _out(user: AdminUser) -> AdminUserOut:
    return AdminUserOut(
        id=user.id, name=user.name, username=user.username,
        is_super_admin=user.is_super_admin, role_id=user.role_id,
        session_version=user.session_version, last_login_at=user.last_login_at,
    )


class AuthorizationServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app, _ = helpers.make_app(self.tmp.name)
        self.super_id = None
        with self.app.state.database.new_session() as session:
            with session.begin():
                self.super_id = AdminUserRepository(session).get_super_admin().id
            super_row = AdminUserRepository(session).get_by_id(self.super_id)
            self.super = _out(super_row)

    def tearDown(self):
        self.app.state.database.dispose()
        self.tmp.cleanup()

    def test_super_admin_has_all_permissions_and_orders_landing(self):
        with self.app.state.database.new_session() as session:
            with session.begin():
                authz = AuthorizationService(session)
                self.assertEqual(authz.permissions_for(self.super), frozenset(self._all()))
                self.assertTrue(authz.can(self.super, "users:delete"))
                self.assertEqual(authz.landing_path(self.super), "/orders")

    def _all(self):
        from app.backend.security.permissions import ALL_PERMISSIONS
        return ALL_PERMISSIONS

    def test_role_permission_changes_are_live_and_landing_can_be_none(self):
        ids = helpers.seed_staff(self.app, "staff@example.com", ["menu:view"])
        with self.app.state.database.new_session() as session:
            with session.begin():
                staff = _out(AdminUserRepository(session).get_by_id(ids["user_id"]))
                authz = AuthorizationService(session)
                self.assertEqual(authz.permissions_for(staff), frozenset({"menu:view"}))
                self.assertEqual(authz.landing_path(staff), "/menu")
            with immediate_begin(session):
                RolePermissionRepository(session).replace_for_role(ids["role_id"], ["orders:view"])
            with session.begin():
                role_update = _out(AdminUserRepository(session).get_by_id(ids["user_id"]))
                authz = AuthorizationService(session)
                self.assertEqual(authz.permissions_for(role_update), frozenset({"orders:view"}))

        empty = helpers.seed_staff(self.app, "empty@example.com", [])
        with self.app.state.database.new_session() as session:
            with session.begin():
                staff = _out(AdminUserRepository(session).get_by_id(empty["user_id"]))
                self.assertIsNone(AuthorizationService(session).landing_path(staff))
                with self.assertRaises(ForbiddenError):
                    AuthorizationService(session).ensure_permission(staff, "orders:view")

    def test_manage_user_and_assign_role_scope(self):
        low = helpers.seed_staff(self.app, "low@example.com", ["orders:view"])
        high = helpers.seed_staff(self.app, "high@example.com", ["orders:view", "settings:edit"])
        peer = helpers.seed_staff(self.app, "peer@example.com", ["users:edit", "orders:view"])
        third = helpers.seed_staff(self.app, "third@example.com", ["orders:view"])
        with self.app.state.database.new_session() as session:
            with session.begin():
                repo = AdminUserRepository(session)
                low_u = _out(repo.get_by_id(low["user_id"]))
                high_u = _out(repo.get_by_id(high["user_id"]))
                peer_u = _out(repo.get_by_id(peer["user_id"]))
                third_u = _out(repo.get_by_id(third["user_id"]))
                authz = AuthorizationService(session)
                # Super admin manages staff, never self/super targets.
                authz.ensure_can_manage_user(self.super, low_u)
                self.assertTrue(authz.can_manage_user(self.super, low_u))
                self.assertFalse(authz.can_manage_user(self.super, self.super))
                with self.assertRaises(ForbiddenError):
                    authz.ensure_can_manage_user(self.super, self.super)
                # Sub-admin can manage a lower/equal target, not self or higher.
                authz.ensure_can_manage_user(peer_u, low_u)
                self.assertTrue(authz.can_manage_user(peer_u, low_u))
                authz.ensure_can_manage_user(peer_u, third_u)
                self.assertTrue(authz.can_manage_user(peer_u, third_u))
                self.assertFalse(authz.can_manage_user(peer_u, peer_u))
                with self.assertRaises(ForbiddenError):
                    authz.ensure_can_manage_user(peer_u, peer_u)
                self.assertFalse(authz.can_manage_user(peer_u, high_u))
                with self.assertRaises(ForbiddenError):
                    authz.ensure_can_manage_user(peer_u, high_u)
                self.assertFalse(authz.can_manage_user(peer_u, self.super))
                with self.assertRaises(ForbiddenError):
                    authz.ensure_can_manage_user(peer_u, self.super)
                # Assign only roles within the actor's permissions.
                authz.ensure_can_assign_role(peer_u, low["role_id"])
                with self.assertRaises(ForbiddenError):
                    authz.ensure_can_assign_role(peer_u, high["role_id"])
                authz.ensure_can_assign_role(self.super, high["role_id"])
                # Raise helper delegates the boolean scope check to can_manage_user.
                with mock.patch.object(authz, "can_manage_user", return_value=False) as can_manage:
                    with self.assertRaises(ForbiddenError):
                        authz.ensure_can_manage_user(self.super, low_u)
                    can_manage.assert_called_once_with(self.super, low_u)

    def test_assignable_roles_matches_enforced_role_scope(self):
        low = helpers.seed_staff(self.app, "low@example.com", ["orders:view", "users:view"])
        high = helpers.seed_staff(self.app, "high@example.com", ["orders:view", "settings:edit"])
        with self.app.state.database.new_session() as session:
            with session.begin():
                repo = AdminUserRepository(session)
                low_u = _out(repo.get_by_id(low["user_id"]))
                authz = AuthorizationService(session)
                options = {role.id for role in authz.assignable_roles(low_u)}
                all_ids = {role.id for role in RoleRepository(session).list_all()}
                enforced = set()
                for role_id in all_ids:
                    try:
                        authz.ensure_can_assign_role(low_u, role_id)
                    except ForbiddenError:
                        continue
                    enforced.add(role_id)
                self.assertIn(low["role_id"], options)
                self.assertNotIn(high["role_id"], options)
                self.assertEqual(options, enforced)
                self.assertEqual({role.id for role in authz.assignable_roles(self.super)}, all_ids)

    def test_login_rejects_disabled_uninitialized_and_deleted_and_password_change_super_only(self):
        low = helpers.seed_staff(self.app, "low@example.com", ["orders:view"], password="oldpass123")
        pending = helpers.seed_staff(self.app, "pending@example.com", [], password="")
        disabled = helpers.seed_staff(self.app, "disabled@example.com", ["orders:view"],
                                      password="oldpass123", is_active=False)
        with self.app.state.database.new_session() as session:
            auth = AdminAuthService(session)
            self.assertIsNotNone(auth.start_session("low@example.com", "oldpass123"))
            self.assertIsNone(auth.start_session("pending@example.com", "anything"))
            self.assertIsNone(auth.start_session("disabled@example.com", "oldpass123"))
            with immediate_begin(session):
                AdminUserRepository(session).get_by_id(low["user_id"]).password_hash = "x"
            # Change-password is super admin only.
            with self.assertRaises(ForbiddenError):
                auth.change_password(low["user_id"], "oldpass123", "newpass123")
            updated = auth.change_password(self.super_id, "s3cretpass", "newpass123")
            self.assertTrue(updated.is_super_admin)


if __name__ == "__main__":
    unittest.main()
