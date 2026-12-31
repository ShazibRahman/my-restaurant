import json
import tempfile
import unittest

from fastapi.testclient import TestClient
from sqlalchemy import select

import tests.helpers as helpers
from app.backend.exceptions import DomainValidationError, ForbiddenError
from app.backend.models import AuditLog
from app.backend.database import immediate_begin
from app.backend.repositories import AdminUserRepository
from app.backend.schemas import AdminUserOut, RoleIn
from app.backend.services import RoleManagementService


class RoleManagementServiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app, _ = helpers.make_app(self.tmp.name)
        self.session = self.app.state.database.new_session()
        with self.session.begin():
            super_row = AdminUserRepository(self.session).get_super_admin()
            self.super = AdminUserOut(
                id=super_row.id, name=super_row.name, username=super_row.username,
                is_super_admin=True, role_id=None,
                session_version=super_row.session_version, last_login_at=super_row.last_login_at,
            )
        self.service = RoleManagementService(self.session)

    def tearDown(self):
        self.session.close()
        self.app.state.database.dispose()
        self.tmp.cleanup()

    def test_create_update_audit_and_assigned_delete_guard(self):
        role = self.service.create_role(
            self.super,
            RoleIn(name="Manager", description="Floor", permissions=["orders:view", "menu:view"]),
        )
        self.assertEqual(role.permissions, ["menu:view", "orders:view"])
        self.assertEqual(role.assigned_users, 0)
        with self.assertRaises(DomainValidationError):
            self.service.create_role(
                self.super, RoleIn(name="manager", permissions=["orders:view"])
            )
        updated = self.service.update_role(
            self.super, role.id,
            RoleIn(name="Manager2", description="Floor + edits", permissions=["orders:view"]),
        )
        self.assertEqual(updated.permissions, ["orders:view"])
        with self.app.state.database.new_session() as session:
            with session.begin():
                entries = session.scalars(
                    select(AuditLog).where(AuditLog.target_type == "role").order_by(AuditLog.id)
                ).all()
                self.assertEqual([e.action for e in entries], ["role_created", "role_updated"])
                details = json.loads(entries[1].details)
                self.assertEqual(details["before"]["name"], "Manager")
                self.assertEqual(details["after"]["name"], "Manager2")
                self.assertEqual(details["removed"], ["menu:view"])
                self.assertNotIn("secret", entries[1].details.lower())

        helper_ids = helpers.seed_staff(self.app, "staff@example.com", ["orders:view"],
                                        role_name="Manager2")
        with self.assertRaises(DomainValidationError):
            self.service.delete_role(self.super, role.id)
        with immediate_begin(self.session):
            AdminUserRepository(self.session).get_by_id(helper_ids["user_id"]).role_id = None
        self.service.delete_role(self.super, role.id)

    def test_non_super_cannot_manage_roles(self):
        staff = helpers.seed_staff(self.app, "staff@example.com", ["users:view"])
        with self.session.begin():
            user = AdminUserRepository(self.session).get_by_id(staff["user_id"])
            actor = AdminUserOut(
                id=user.id, name=user.name, username=user.username,
                is_super_admin=False, role_id=user.role_id,
                session_version=user.session_version, last_login_at=user.last_login_at,
            )
        with self.assertRaises(ForbiddenError):
            self.service.list_roles(actor)
        with self.assertRaises(ForbiddenError):
            self.service.create_role(actor, RoleIn(name="X", permissions=["orders:view"]))


class RoleRoutesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app, _ = helpers.make_app(self.tmp.name)
        self.client = TestClient(self.app)
        helpers.login_admin(self.client)

    def tearDown(self):
        self.client.close()
        self.app.state.database.dispose()
        self.tmp.cleanup()

    def test_roles_page_has_compact_rows_and_shared_dialog(self):
        with self.assertLogs("restaurant.roles", level="INFO") as logs:
            created = self.client.post("/admin/roles", data={
                "name": "Floor", "description": "Takes orders",
                "permissions": ["orders:view", "menu:view"],
            }, follow_redirects=False)
        self.assertEqual(created.status_code, 303)
        output = "\n".join(logs.output)
        self.assertIn("role_created", output)
        self.assertIn("method=POST path='<admin>/roles'", output)
        self.assertIn("role_id=", output)
        self.assertIn("name='Floor'", output)
        self.assertIn("permission_count=", output)
        from app.backend.repositories import RoleRepository
        with self.app.state.database.new_session() as session:
            with session.begin():
                role_id = RoleRepository(session).get_by_name("Floor").id
        page = self.client.get("/admin/roles").text
        self.assertIn('data-role-create', page)
        self.assertIn('id="role-dialog"', page)
        self.assertIn(f'data-role-action="/admin/roles/{role_id}/update"', page)
        self.assertIn('data-role-name="Floor"', page)
        self.assertIn('data-role-description="Takes orders"', page)
        self.assertIn('data-role-permissions="menu:view orders:view"', page)
        self.assertIn('data-role-form', page)
        self.assertIn('data-permissions-url="/admin/roles/permissions"', page)
        self.assertIn("2 permissions", page)
        self.assertIn("0 users", page)
        self.assertIn('data-confirm="Delete role Floor?"', page)
        self.assertNotIn('class="role-card"', page)
        self.assertNotIn('class="role-create-card"', page)

        helpers.seed_staff(self.app, "floor@example.com", ["orders:view"], role_name="Floor")
        assigned_page = self.client.get("/admin/roles").text
        self.assertNotIn(f'action="/admin/roles/{role_id}/delete"', assigned_page)
        self.assertIn("Assigned to 1 user", assigned_page)
        self.assertIn('aria-label="Cannot delete Floor — assigned to 1 user"', assigned_page)
        self.assertIn(
            'class="sr-only">Cannot delete Floor — assigned to 1 user. Reassign before deleting.</span>',
            assigned_page,
        )

    def test_roles_js_uses_shared_dialog_and_compact_permission_builder(self):
        from tests.test_app import STATIC_DIR

        js = (STATIC_DIR / "roles.js").read_text()
        for snippet in (
            "data-role-create",
            "data-role-edit",
            "data-role-dialog-close",
            "showModal",
            "form.action =",
            "setOpen(false)",
            "permission-grid",
            "data-permission-summary",
        ):
            self.assertIn(snippet, js)
        css = (STATIC_DIR / "style.css").read_text()
        self.assertIn(
            ".role-dialog .role-form { flex: 1 1 auto; min-height: 0; display: flex; flex-direction: column; gap: 0; }",
            css,
        )

    def test_roles_js_retries_catalog_and_guards_loading_save(self):
        from tests.test_app import STATIC_DIR

        js = (STATIC_DIR / "roles.js").read_text()
        loading_call = "loadCatalog(form.dataset.permissionsUrl)"
        self.assertLess(js.index("saveButton.disabled = true;"), js.index(loading_call))
        then_block = js.split(
            "loadCatalog(form.dataset.permissionsUrl).then(function (modules) {", 1
        )[1].split("}).catch(function () {", 1)[0]
        self.assertGreater(
            then_block.index("saveButton.disabled = false;"),
            then_block.index("updateBuilderSummary();"),
        )
        catch_block = js.split("}).catch(function () {", 1)[1]
        self.assertTrue(catch_block.lstrip().startswith("catalogPromise = null;"))
        self.assertLess(
            catch_block.index("catalogPromise = null;"),
            catch_block.index("if (sequence !== openSequence) return;"),
        )
        self.assertIn("Close and reopen to try again.", catch_block)

    def test_mobile_role_dialog_selector_matches_base_specificity(self):
        from tests.test_app import STATIC_DIR

        css = (STATIC_DIR / "style.css").read_text()
        mobile = css.split("@media (max-width: 700px) {", 1)[1]
        self.assertIn(".user-edit-dialog.role-dialog { max-height: 92vh; }", mobile)
        self.assertIn(".user-edit-dialog.role-dialog { width: calc(100vw - 16px); }", mobile)
        self.assertNotIn("\n  .role-dialog { max-height: 92vh; }", mobile)
        self.assertNotIn("\n  .role-dialog { width: calc(100vw - 16px); }", mobile)

    def test_permissions_catalog_api_is_super_admin_only(self):
        response = self.client.get("/admin/roles/permissions")
        self.assertEqual(response.status_code, 200)
        modules = response.json()["modules"]
        self.assertEqual([m["id"] for m in modules],
                         ["orders", "reports", "menu", "tables", "settings", "users"])
        self.assertEqual(modules[0]["permissions"][0],
                         {"id": "orders:view", "name": "View Orders"})
        helpers.seed_staff(self.app, "staff@example.com", ["settings:view"])
        staff = TestClient(self.app)
        try:
            helpers.login_admin(staff, username="staff@example.com", password="s3cretpass")
            self.assertEqual(staff.get("/admin/roles/permissions").status_code, 403)
        finally:
            staff.close()

    def test_super_admin_creates_updates_and_deletes_role_and_non_super_gets_403(self):
        page = self.client.get("/admin/roles")
        self.assertEqual(page.status_code, 200)
        created = self.client.post("/admin/roles", data={
            "name": "Floor", "description": "Orders view",
            "permissions": ["orders:view", "menu:view"],
        }, follow_redirects=False)
        self.assertEqual(created.status_code, 303)
        self.assertIn("ok=Role+created.", created.headers["location"])
        self.assertIn("Floor", self.client.get("/admin/roles").text)

        helpers.seed_staff(self.app, "staff@example.com", ["orders:view"])
        with self.app.state.database.new_session() as session:
            with session.begin():
                role_id = session.scalar(
                    select(AuditLog.target_id).where(AuditLog.action == "role_created")
                )
        # Non-super cannot access the page.
        staff_client = TestClient(self.app)
        try:
            helpers.login_admin(staff_client, username="staff@example.com", password="s3cretpass")
            path = self.app.state.admin_path + "/roles"
            self.assertEqual(staff_client.get(path).status_code, 403)
        finally:
            staff_client.close()
        # Unassigned role delete works.
        deleted = self.client.post(f"/admin/roles/{role_id}/delete", follow_redirects=False)
        self.assertEqual(deleted.status_code, 303)
        from app.backend.models import Role
        with self.app.state.database.new_session() as session:
            self.assertIsNone(session.get(Role, role_id))


if __name__ == "__main__":
    unittest.main()
