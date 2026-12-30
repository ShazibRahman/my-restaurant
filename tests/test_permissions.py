import unittest

from pydantic import ValidationError

from app.backend.schemas import RoleIn, StaffUserIn
from app.backend.security.permissions import (
    ALL_PERMISSIONS,
    PERMISSION_GROUPS,
    is_valid_permission,
    permission_catalog,
)


class PermissionCatalogTests(unittest.TestCase):
    def test_catalog_is_grouped_flat_and_unique(self):
        flat = [p for group in PERMISSION_GROUPS.values() for p in group]
        self.assertEqual(len(flat), len(set(flat)))
        self.assertEqual(frozenset(flat), ALL_PERMISSIONS)
        self.assertIn("orders:view", ALL_PERMISSIONS)
        self.assertIn("users:delete", ALL_PERMISSIONS)
        self.assertTrue(is_valid_permission("menu:create"))
        self.assertFalse(is_valid_permission("menu:godmode"))
        modules = permission_catalog()
        self.assertEqual([m["id"] for m in modules],
                         ["orders", "reports", "menu", "tables", "settings", "users"])
        self.assertEqual(modules[0]["permissions"][0],
                         {"id": "orders:view", "name": "View Orders"})
        for module in modules:
            self.assertTrue(module["name"])
            self.assertTrue(module["icon"])
            for permission in module["permissions"]:
                self.assertIn(permission["id"], ALL_PERMISSIONS)
                self.assertTrue(permission["name"])


class RoleInTests(unittest.TestCase):
    def test_permissions_are_validated_deduped_and_sorted(self):
        data = RoleIn(name="  Manager  ", permissions=["orders:view", "menu:view", "orders:view"])
        self.assertEqual(data.name, "Manager")
        self.assertEqual(data.permissions, ["menu:view", "orders:view"])
        action_only = RoleIn(name="Editor", permissions=["orders:edit", "menu:create"])
        self.assertEqual(
            action_only.permissions,
            ["menu:create", "menu:view", "orders:edit", "orders:view"],
        )
        with self.assertRaises(ValidationError):
            RoleIn(name="Bad", permissions=["orders:view", "nope:view"])
        with self.assertRaises(ValidationError):
            RoleIn(name="Empty", permissions=[])
        with self.assertRaises(ValidationError):
            RoleIn(name="   ", permissions=["orders:view"])


class StaffUserInTests(unittest.TestCase):
    def test_staff_requires_name_and_email(self):
        valid = StaffUserIn(name="  Asha  ", username="ASHA@Example.com", role_id=2)
        self.assertEqual(valid.name, "Asha")
        self.assertEqual(valid.username, "asha@example.com")
        with self.assertRaises(ValidationError):
            StaffUserIn(name="", username="asha@example.com", role_id=2)
        with self.assertRaises(ValidationError):
            StaffUserIn(name="Asha", username="not-an-email", role_id=2)


if __name__ == "__main__":
    unittest.main()
