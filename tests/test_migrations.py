import sqlite3
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import inspect, text

from app.backend.database import Database


class MigrationTests(unittest.TestCase):
    def _make_old_db(self, path: Path, admins: int = 1) -> None:
        con = sqlite3.connect(path)
        try:
            con.executescript(
                """
                CREATE TABLE admin_users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username VARCHAR(254) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    is_active BOOLEAN NOT NULL,
                    session_version INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    last_login_at INTEGER
                );
                CREATE TABLE admin_password_resets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    admin_user_id INTEGER NOT NULL,
                    token_hash VARCHAR(64) NOT NULL UNIQUE,
                    created_at INTEGER NOT NULL,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE orders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    table_id INTEGER NOT NULL,
                    generation INTEGER NOT NULL,
                    session_id VARCHAR(64) NOT NULL,
                    request_id VARCHAR(64),
                    status VARCHAR(20) NOT NULL,
                    total_cents INTEGER NOT NULL,
                    version INTEGER NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                """
            )
            for i in range(1, admins + 1):
                con.execute(
                    "INSERT INTO admin_users (username, password_hash, is_active, session_version, created_at) "
                    "VALUES (?, ?, 1, 1, ?)",
                    (f"admin{i}@example.com", f"hash-{i}", 100 + i),
                )
            con.execute(
                "INSERT INTO admin_password_resets (admin_user_id, token_hash, created_at, expires_at) "
                "VALUES (1, 'tokenhash', 200, 500)"
            )
            con.commit()
        finally:
            con.close()

    def test_existing_db_upgrades_and_preserves_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "old.db"
            self._make_old_db(db_path, admins=2)
            db = Database(db_path)
            try:
                with self.assertLogs("restaurant.migrations", level="INFO") as logs:
                    db.init_schema()
                self.assertIn("schema_migration from=0 to=4", "\n".join(logs.output))
                with db.engine.connect() as conn:
                    columns = {c["name"] for c in inspect(conn).get_columns("admin_users")}
                    self.assertTrue(
                        {"name", "is_super_admin", "role_id", "password_initialized_at", "deleted_at"}
                        <= columns
                    )
                    self.assertEqual(conn.execute(text("PRAGMA user_version")).scalar(), 4)
                    table_names = set(inspect(conn).get_table_names())
                    self.assertIn("notification_reads", table_names)
                    self.assertIn("settings", table_names)
                    read_columns = {
                        c["name"] for c in inspect(conn).get_columns("notification_reads")
                    }
                    self.assertEqual(read_columns, {"admin_user_id", "read_through"})
                    fks = inspect(conn).get_foreign_keys("notification_reads")
                    self.assertTrue(any(
                        fk["constrained_columns"] == ["admin_user_id"]
                        and fk["referred_table"] == "admin_users"
                        and fk["referred_columns"] == ["id"]
                        and str(fk.get("options", {}).get("ondelete", "")).upper() == "CASCADE"
                        for fk in fks
                    ), fks)
                    order_columns = {c["name"] for c in inspect(conn).get_columns("orders")}
                    self.assertIn("request_fingerprint", order_columns)
                    order_indexes = {idx["name"] for idx in inspect(conn).get_indexes("orders")}
                    self.assertIn("idx_orders_status_updated", order_indexes)
                    indexes = {idx["name"] for idx in inspect(conn).get_indexes("admin_users")}
                    self.assertIn("ix_admin_users_role_id", indexes)
                    rows = conn.execute(text(
                        "SELECT id, password_hash, is_active, is_super_admin, "
                        "password_initialized_at, name, role_id, deleted_at "
                        "FROM admin_users ORDER BY id"
                    )).mappings().all()
                    self.assertEqual(len(rows), 2)
                    self.assertEqual(rows[0]["password_hash"], "hash-1")
                    self.assertEqual(rows[0]["is_super_admin"], 1)
                    self.assertEqual(rows[0]["password_initialized_at"], 101)
                    self.assertIsNone(rows[0]["name"])
                    self.assertEqual(rows[1]["password_hash"], "hash-2")
                    self.assertEqual(rows[1]["is_super_admin"], 0)
                    self.assertEqual(rows[1]["is_active"], 0)
                    self.assertEqual(rows[1]["password_initialized_at"], 102)
                    token = conn.execute(text(
                        "SELECT token_hash, purpose FROM admin_password_resets"
                    )).mappings().one()
                    self.assertEqual(dict(token), {"token_hash": "tokenhash", "purpose": "reset"})
            finally:
                db.dispose()

    def test_fresh_db_is_idempotent_and_seeds_categories_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "fresh.db")
            try:
                db.init_schema()
                db.init_schema()
                with db.engine.connect() as conn:
                    self.assertEqual(conn.execute(text("PRAGMA user_version")).scalar(), 4)
                    self.assertIn("notification_reads", set(inspect(conn).get_table_names()))
                    order_columns = {c["name"] for c in inspect(conn).get_columns("orders")}
                    self.assertIn("request_fingerprint", order_columns)
                    order_indexes = {idx["name"] for idx in inspect(conn).get_indexes("orders")}
                    self.assertIn("idx_orders_status_updated", order_indexes)
                    tables = set(inspect(conn).get_table_names())
                    self.assertTrue(
                        {"admin_users", "admin_password_resets", "roles",
                         "role_permissions", "audit_logs", "categories"} <= tables
                    )
                    count = conn.execute(text("SELECT COUNT(*) FROM categories")).scalar()
                    self.assertEqual(count, 3)
            finally:
                db.dispose()

    def test_version_gate_prevents_second_backfill(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "old.db"
            self._make_old_db(db_path, admins=2)
            db = Database(db_path)
            try:
                db.init_schema()
                with db.engine.begin() as conn:
                    conn.execute(text("UPDATE admin_users SET is_active=1 WHERE id=2"))
                db.init_schema()
                with db.engine.connect() as conn:
                    active = conn.execute(
                        text("SELECT is_active FROM admin_users WHERE id=2")
                    ).scalar()
                self.assertEqual(active, 1)
            finally:
                db.dispose()


if __name__ == "__main__":
    unittest.main()
